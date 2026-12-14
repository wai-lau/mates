"""Working files a commit does not hold: `mates send --include` carries them into a Qwen worktree,
and `mates merge --copy-back` brings Qwen's changes back without a commit (owner decision,
2026-12-13: for a project whose files are untracked and never committed).

The included files go into the task's base: an extra commit on the lead's HEAD (`include_base`)
holding them as the lead has them. Check, diff, the guard flags and copy-back all compare
against it (`base_of`), so they show only what Qwen changed in those files afterwards. The
task's own `base` stays the lead's HEAD, so "lead moved" means what it always did.
"""
import contextlib
import os
import tempfile
from pathlib import Path, PurePosixPath

import cli
import secretnames
from gitsafe import git_lead, git_safe

MAX_FILES = 500  # an include that names a folder of build output is a mistake, not a task
NEVER = (".git", ".mates")  # git's own files and Qwen's protocol folder, at any depth


class Refused(Exception):
    pass


def base_of(task):
    """The commit Qwen's work is checked, diffed and flagged against."""
    return task.get("include_base") or task["base"]


def clean(rel, secrets=True):
    """`rel` as a plain path inside the repo ("a/b"), or Refused: absolute, `..`, git's or
    mates' own folders, another pane's worktree, or (with `secrets`) a secret-looking name."""
    p = PurePosixPath(rel)
    parts = p.parts
    if not rel or p.is_absolute() or not parts or ".." in parts:
        raise Refused(f"{rel or '(empty)'}: not a path inside the repo")
    if any(x in NEVER for x in parts) or parts[:2] == (".claude", "worktrees"):
        raise Refused(f"{rel}: mates and git files are never copied")
    if secrets and (hit := secretnames.secret_part(p.as_posix())):
        raise Refused(f"{rel}: {hit} looks like a secret; copy it by hand if Qwen must have it")
    return p.as_posix()


def _no_link_on_the_way(root, rel):
    cur = Path(root)
    for part in PurePosixPath(rel).parts:
        cur = cur / part
        if cur.is_symlink():
            raise Refused(f"{rel}: {cur.relative_to(root)} is a symlink; links are never copied")


def _read(root, rel):
    """(git mode, bytes) of the lead's file `rel`, read with no link followed."""
    try:
        kind, data = cli._read_nofollow(str(root), rel)
    except FileNotFoundError:
        raise Refused(f"{rel}: no such file") from None
    except OSError as e:
        raise Refused(f"{rel}: {e}") from None
    if kind != "file":
        raise Refused(f"{rel}: a symlink; links are never copied")
    exe = os.lstat(Path(root, rel)).st_mode & 0o111
    return ("100755" if exe else "100644"), data


def collect(root, spec):
    """{path: (mode, bytes)} for the comma-separated files and folders in `spec`, from the
    lead's checkout. Refused for a path outside the repo, a link anywhere, a secret-looking
    name, a missing path, or more than MAX_FILES files."""
    root = Path(root).resolve()
    out = {}
    for name in (s.strip() for s in spec.split(",")):
        if not name:
            continue
        rel = clean(name)
        _no_link_on_the_way(root, rel)
        top = root / rel
        if not top.resolve().is_relative_to(root):
            raise Refused(f"{rel}: outside the repo")
        if not os.path.lexists(top):
            raise Refused(f"{rel}: no such file or folder")
        if top.is_dir():
            for d, dirs, files in os.walk(top):
                for x in sorted(dirs + files):
                    sub = Path(d, x).relative_to(root).as_posix()
                    if Path(d, x).is_symlink():
                        raise Refused(f"{sub}: a symlink; links are never copied")
                    if x in files:
                        out[clean(sub)] = _read(root, sub)
        else:
            out[rel] = _read(root, rel)
        if len(out) > MAX_FILES:
            raise Refused(f"more than {MAX_FILES} files; name fewer")
    return out


def build_base(root, n, lead, files):
    """A commit on `lead` whose tree is the lead's tree plus `files`; kept on
    refs/mates/include/<n> so git's cleanup does not drop it while the task is open."""
    with tempfile.TemporaryDirectory(prefix="mates-include-") as tmp:
        idx = Path(tmp) / "index"
        git_safe(root, n, "read-tree", lead, index=idx, attrs=lead)
        rows = []
        for rel, (mode, data) in sorted(files.items()):
            sha = git_safe(root, n, "hash-object", "-w", "--no-filters", "--stdin", input=data,
                           attrs=lead).stdout.decode().strip()
            rows.append(f"{mode} {sha}\t{rel}\0")
        git_safe(root, n, "update-index", "--add", "-z", "--index-info", input="".join(rows),
                 index=idx, attrs=lead)
        tree = git_safe(root, n, "write-tree", index=idx, attrs=lead).stdout.strip()
    commit = git_lead(root, "commit-tree", tree, "-p", lead,
                      "-m", f"mates qwen-{n}: files included in the task").stdout.strip()
    git_lead(root, "update-ref", f"refs/mates/include/{n}", commit)
    return commit


def place(root, n, commit, paths, branch, lead):
    """Write `paths` as `commit` has them into Qwen worktree n (git's checkout, in the reset's
    sandbox: a link Qwen left in the way is replaced, never followed)."""
    with tempfile.TemporaryDirectory(prefix="mates-include-") as tmp:
        idx = Path(tmp) / "index"
        git_safe(root, n, "read-tree", commit, index=idx, attrs=lead)
        git_safe(root, n, "checkout-index", "-f", "-z", "--stdin",
                 input="".join(p + "\0" for p in paths), index=idx, attrs=lead, branch=branch)


def _lead_blob(root, rel):
    """The blob id of the lead's file `rel` now, or None when there is none. Refused for a link."""
    try:
        kind, data = cli._read_nofollow(str(root), rel)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise Refused(f"{rel}: {e}") from None
    if kind != "file":
        raise Refused(f"{rel}: a symlink in the checkout; copy back by hand")
    out = git_lead(root, "hash-object", "--no-filters", "--stdin", input=data).stdout
    return out.decode().strip()


def plan_copy_back(root, base, tree):
    """[(path, new blob or None, new mode)] for every path Qwen changed from `base` to `tree`.
    Refused, naming the file, when the lead's checkout no longer has a path as `base` has it
    (its own edit since: never overwritten), or for a link or submodule."""
    out = git_lead(root, "diff-tree", "-r", "-z", "--no-renames", base, tree).stdout.split("\0")
    plan = []
    for meta, path in zip(out[0::2], out[1::2], strict=False):
        if not meta.startswith(":"):
            continue
        old_mode, new_mode, old_sha, new_sha, status = meta[1:].split(" ")
        rel = clean(path, secrets=False)
        if {old_mode, new_mode} & {"120000", "160000"}:
            raise Refused(f"{rel}: a link or submodule; copy back by hand")
        want = None if status.startswith("A") else old_sha
        if _lead_blob(root, rel) != want:
            raise Refused(f"{rel} has local changes in the checkout since the task's base")
        plan.append((rel, None if status.startswith("D") else new_sha, new_mode))
    return plan


def _dir_fd(root, rel, create):
    """An fd on the folder holding `rel`, every folder opened with no link followed."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    for part in PurePosixPath(rel).parts[:-1]:
        if create:
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, 0o755, dir_fd=fd)
        try:
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        finally:
            os.close(fd)
        fd = nfd
    return fd


def copy_back(root, plan):
    """Write (or delete) each planned path in the lead's checkout. Nothing is staged or
    committed."""
    for rel, sha, mode in plan:
        name = PurePosixPath(rel).name
        fd = _dir_fd(root, rel, create=sha is not None)
        try:
            if sha is None:
                os.unlink(name, dir_fd=fd)
                continue
            data = git_lead(root, "cat-file", "blob", sha, input=b"").stdout
            tmp = f".{name}.mates-{os.getpid()}"
            wfd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                          0o755 if mode == "100755" else 0o644, dir_fd=fd)
            with os.fdopen(wfd, "wb") as f:
                f.write(data)
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            os.close(fd)
