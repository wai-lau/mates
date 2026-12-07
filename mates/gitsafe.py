"""Git on a Qwen worktree without trusting anything Qwen can write.

A Qwen worktree's `.git` file, its admin folder's `commondir`, a `.git` folder
planted under `.mates/`, a tracked hooks folder or a `.gitattributes` could all
steer a plain `git` run there into running a command as Wai, or into hiding a
change from the lead. `git_safe` never lets git discover the repo: the git dirs
come from the lead's checkout (trusted) and the read-only
`<common>/worktrees/*/gitdir` files, the index is a temp file unless the caller
names one, and hooks, fsmonitor, external diff and textconv are off.
Attributes come from a lead commit (`--attr-source`), never from Qwen's files,
and every filter driver is blanked, so no clean/smudge/process program runs.
"""
import contextlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")
DIFF_SAFE = ("--no-ext-diff", "--no-textconv")
DIFF_COMMANDS = {"diff", "log", "show"}
FILTER_KEYS = ("clean", "smudge", "process")
ALWAYS_BLANK = ("lfs",)  # blanked even when not configured (git lfs install adds it globally)


class GitError(RuntimeError):
    pass


def worktree(root, n):
    return Path(root) / ".claude" / "worktrees" / f"mates-qwen-{n}"


def _argv(args):
    args = list(args)
    if args and args[0] in DIFF_COMMANDS:
        args[1:1] = DIFF_SAFE
    return ["git", *SAFE, *args]


def _env():
    """The caller's environment without GIT_* variables that could redirect git (the
    commit identity ones stay)."""
    return {k: v for k, v in os.environ.items()
            if not k.startswith("GIT_") or k.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_"))}


def _run(argv, cwd, env, check, input):
    # bytes in, bytes out (a file's raw content for hash-object); otherwise text, decoded with
    # surrogateescape: a path or a binary diff that is not UTF-8 survives the round trip (a
    # name `caf\xe9.txt` reaches os.open as the same bytes) instead of raising UnicodeDecodeError
    r = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=not isinstance(input, bytes), input=input,
                       errors=None if isinstance(input, bytes) else "surrogateescape")
    if check and r.returncode != 0:
        err = r.stderr.strip()
        raise GitError(lossy(err) if isinstance(err, str) and err else err or f"{' '.join(argv)} exited {r.returncode}")
    return r


def lossy(text):
    """Git text (surrogateescape-decoded) as plain printable text: bytes that were not UTF-8
    become U+FFFD."""
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def lead_moved(root, base):
    """True when the lead's HEAD is no longer the task's base commit (the lead committed after the
    send, so flags for files Qwen never named may be the lead's changes, not Qwen's spreading);
    None when it cannot be told. The retro for 11-29: a close with 12 unnamed-file flags."""
    if not base:
        return None
    try:
        return git_lead(root, "rev-parse", "HEAD").stdout.strip() != base
    except Exception:  # never fails the log line
        return None


def git_lead(root, *args, check=True, input=None, attrs=None):
    """Git in the lead's own checkout `root` (normal discovery), with the same flags.
    `attrs`: read attributes from that tree-ish, not the checkout (merge's fast-forward
    uses the task base, so a merged `.gitattributes` picks no filter while it lands)."""
    argv = _argv(args)
    if attrs is not None:
        argv[1:1] = [f"--attr-source={attrs}"]
    return _run(argv, root, _env(), check, input)


def dirs(root, n):
    """(common git dir, admin folder, worktree) for Qwen worktree n. The admin folder is
    the entry under `<common>/worktrees/` whose `gitdir` file names `<worktree>/.git`."""
    common = Path(git_lead(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
    wt = worktree(root, n)
    want = str(wt / ".git")
    for d in sorted((common / "worktrees").glob("*")):
        try:
            if (d / "gitdir").read_text().strip() == want:
                return common, d, wt
        except OSError:
            continue
    raise GitError(f"no git worktree entry for {wt}")


def _filter_blanks(root):
    """`-c` pairs that switch off every filter driver the lead's config (repo, global,
    system) defines, plus lfs: empty commands, not required."""
    out = git_lead(root, "config", "--name-only", "--get-regexp", r"^filter\.", check=False).stdout
    names = set(ALWAYS_BLANK)
    for key in out.splitlines():
        name, _, var = key[len("filter."):].rpartition(".")
        if name:
            names.add(name)
    flags = []
    for name in sorted(names):
        for var in FILTER_KEYS:
            flags += ["-c", f"filter.{name}.{var}="]
        flags += ["-c", f"filter.{name}.required=false"]
    return flags


SANDBOX_BASE = ("--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-all", "--die-with-parent")
ADMIN_RO = ("gitdir", "commondir", "config.worktree", "locked")  # what dirs() and later git runs trust
_SANDBOX = {}  # "bwrap": its path once it is known to work in this process, "" when it does not


def sandbox_bwrap():
    """bwrap's path when it can make a sandbox here, else "" (not installed, or no user
    namespaces: a nested sandbox in the tests or in `mates check`). Tried once per process."""
    if "bwrap" not in _SANDBOX:
        bw = shutil.which("bwrap") or ""
        try:
            ok = bw and subprocess.run([bw, *SANDBOX_BASE, "--", "true"], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        _SANDBOX["bwrap"] = bw if ok else ""
    return _SANDBOX["bwrap"]


def _sandbox(common, admin, wt, index, branch):
    """bwrap argv in which only what a reset of worktree `wt` onto `branch` writes is
    writable: the worktree, its admin folder (HEAD, ORIG_HEAD, logs/HEAD, index and their
    locks) minus the files that name the worktree, the index's folder, the folder holding
    the branch ref (its .lock goes beside it) and the branch's reflog. The rest of the
    machine, the lead's checkout and the other refs included, is read-only, so a folder
    Qwen swaps for a symlink mid-run cannot steer a write outside. Empty when bwrap
    cannot make a sandbox here: then git runs unsandboxed, as before (still safe against
    a planted symlink, which git replaces; only a precisely timed swap stays open)."""
    bw = sandbox_bwrap()
    if not bw:
        return []
    parts = Path(branch).parts
    if not parts or Path(branch).is_absolute() or ".." in parts:
        raise GitError(f"bad branch name: {branch}")
    ref = common / "refs" / "heads" / branch
    log = common / "logs" / "refs" / "heads" / branch
    for d in (ref.parent, log.parent):  # a packed or new branch has no folder yet: bwrap binds what exists
        d.mkdir(parents=True, exist_ok=True)
    rw = [wt, admin, Path(index).parent, ref.parent, log if log.is_file() else log.parent]
    argv = [bw, *SANDBOX_BASE]
    for p in rw:
        argv += ["--bind", str(p), str(p)]
    for name in ADMIN_RO:
        if (admin / name).is_file():
            argv += ["--ro-bind", str(admin / name), str(admin / name)]
    return [*argv, "--chdir", str(wt), "--"]


def git_safe(root, n, *args, index=None, check=True, input=None, attrs=None, objects=None, branch=None):
    """Run git on Qwen worktree n. `index` is the index file to use (default: a fresh
    temp file, deleted afterwards). `attrs` is the trusted tree-ish attributes are read
    from (default: the lead's HEAD); Qwen's `.gitattributes` files are never read.
    `objects`: a private quarantine folder new objects go to (the shared store is still
    read, as an alternate); `promote` moves them over once they are trusted.
    `branch`: run in a bwrap sandbox where only the worktree, its git admin files, the
    index and that branch's ref are writable (`_sandbox`), for commands that write the tree.
    Returns the CompletedProcess (text mode); `check=True` raises GitError(stderr) on
    a non-zero exit."""
    common, admin, wt = dirs(root, n)
    if attrs is None:
        attrs = git_lead(root, "rev-parse", "HEAD").stdout.strip()
    pre = [f"--attr-source={attrs}", *_filter_blanks(root)]
    with contextlib.ExitStack() as stack:
        if index is None:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="mates-index-"))
            index = Path(tmp) / "index"
        env = dict(_env(), GIT_DIR=str(admin), GIT_COMMON_DIR=str(common), GIT_WORK_TREE=str(wt),
                   GIT_INDEX_FILE=str(index))
        if objects is not None:
            env.update(GIT_OBJECT_DIRECTORY=str(objects), GIT_ALTERNATE_OBJECT_DIRECTORIES=str(common / "objects"))
        argv = _argv(args)
        box = _sandbox(common, admin, wt, index, branch) if branch is not None and objects is None else []
        return _run(box + argv[:1] + pre + argv[1:], wt, env, check, input)


def promote(root, objects):
    """Move the objects in quarantine folder `objects` into the shared store (loose objects
    and packs, as `git add` writes them), skipping any the store has. Each file is copied
    under a temp name and renamed, so a reader never sees half an object."""
    common = Path(git_lead(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
    dest = common / "objects"
    src = Path(objects)
    for f in sorted(src.rglob("*")):
        if not f.is_file() or f.is_symlink():
            continue
        rel = f.relative_to(src)
        if rel.parts[0] not in ("pack",) and not (len(rel.parts) == 2 and len(rel.parts[0]) == 2):
            continue  # loose objects are <2 hex>/<rest>; anything else is not an object
        out = dest / rel
        if out.exists():
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=".mates-")
        try:
            with os.fdopen(fd, "wb") as w, open(f, "rb") as r:
                shutil.copyfileobj(r, w)
            os.chmod(tmp, 0o444)
            os.replace(tmp, out)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
