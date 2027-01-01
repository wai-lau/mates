"""Check and diff commands: run a check on a worktree, view the diff against the task's base."""
import contextlib
import hashlib
import os
import re
import signal
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import cli
import fsutil
import gitsafe
import guard
import include
import runtime
import session
from gitsafe import GitError, git_lead, git_safe


def _rmtree(path):
    fsutil.force_rmtree(path)


@contextlib.contextmanager
def _unpacked(root, n, tree, base):
    """`tree` written to a fresh Wai-private folder under the mates state folder, outside
    every worktree; removed after. No folder above it is Qwen's, so no file Qwen wrote
    (a `.mates/pytest.ini`, a conftest.py in a parent) can change the check; `qwen exec`
    mounts only this folder. `checkout-index`, not `git archive`, so a Qwen-edited
    `.gitattributes` export-ignore drops nothing."""
    stage = Path(tempfile.mkdtemp(prefix=f"{n}-", dir=fsutil.state_dir("checks")))
    try:
        with tempfile.TemporaryDirectory(prefix="mates-check-index-") as tmp:
            idx = Path(tmp) / "index"
            git_safe(root, n, "read-tree", tree, index=idx, attrs=base)
            git_safe(root, n, "checkout-index", "-a", "-f", f"--prefix={stage}/", index=idx, attrs=base)
        yield stage
    finally:
        _rmtree(stage)


def _check_args(args):
    """N and the command after `--`; no `--`: None (reuse the task's check)."""
    if {"-h", "--help"} & set(args[:args.index("--")] if "--" in args else args):
        cli._parser("check", "mates check N [-- <cmd>]").parse_args(["--help"])
    if not args or (len(args) > 1 and (args[1] != "--" or len(args) < 3)):
        cli.die("usage: mates check N [-- <cmd>]")
    rest = args[2:]
    return cli._int(args[0]), (None if not rest else rest[0] if len(rest) == 1 else shlex.join(rest))


def _sweep_checks(older_than_s=86400):
    """Remove unpacked check copies left by a check that was killed past its cleanup (the
    SIGKILL of a parent); a check lives at most cli.CHECK_TIMEOUT_S, so a day-old folder is stale."""
    base = fsutil.state_dir("checks")
    cutoff = time.time() - older_than_s
    for d in Path(base).iterdir():
        with contextlib.suppress(OSError):
            if d.stat().st_mtime < cutoff:
                _rmtree(d)


def run_check(root, state, n, tree, base, cmd):
    """Run `cmd` in the check sandbox (`qwen exec`) on `tree`, unpacked with `base`'s
    attributes: the one runner for `mates check` and `mates send --check`. Returns
    (exit status, output). The output is Qwen's code's, so control characters are made
    visible (`shown`). Past cli.CHECK_TIMEOUT_S the whole check is killed (its process group;
    the sandbox dies with its parent) and fails with status 124 and a "timed out" line."""
    env = {k: v for k, v in os.environ.items() if k not in cli.SANDBOX_VARS}
    env.update(cli.sandbox_env(root, state.get("runtime")))
    _sweep_checks()
    procs = []

    def killed(sig, _frame):
        for pr in procs:
            with contextlib.suppress(OSError):
                os.killpg(pr.pid, signal.SIGKILL)
            with contextlib.suppress(OSError):
                pr.wait(timeout=5)
        raise SystemExit(128 + sig)  # the `with` below removes the unpacked copy on the way out

    old = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGHUP):
            old[sig] = signal.signal(sig, killed)
    try:
        with _unpacked(root, n, tree, base) as folder:
            env["QWEN_CHECK_DIR"] = str(folder)
            p = subprocess.Popen([session._qwen(), "exec", "--", "sh", "-c", cmd], cwd="/", env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 start_new_session=True)
            procs.append(p)
            timed_out = False
            try:
                raw, _ = p.communicate(timeout=cli.CHECK_TIMEOUT_S)
                code = p.returncode
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                raw, _ = p.communicate()
                code, timed_out = 124, True
    finally:
        for sig, h in old.items():
            signal.signal(sig, h)
    out = cli.shown(raw.decode("utf-8", "replace"))
    if timed_out:  # after shown: this line is mates' own, not the check's
        out += f"\nmates: check timed out after {cli.CHECK_TIMEOUT_S} s and was killed\n"
    return code, out


MISSING_TOOL = re.compile(r"command not found|: not found\s*$|No such file or directory"
                          r"|Executable doesn't exist|No module named"
                          r"|^npm (?:ERR!|error) could not determine executable", re.M)


def missing_tool(output):
    """The first line of a check's output that says a command or file is missing, or None. A check
    can exit 0 all the same: a scene check printed 0 linter warnings because the linter was not
    there, and its task was merged on that (the retro for 2026-12-22)."""
    line = next((ln for ln in output.splitlines() if MISSING_TOOL.search(ln)), None)
    return line and line.strip()[:200]


def check(args):
    n, cmd = _check_args(args)
    root = cli._lead_root()
    state = cli._load(root)
    q = cli._qentry(state, n)
    db = cli._db(root)
    task = q.get("task")
    if cmd is None:
        cmd = (task or {}).get("send_check") or (task or {}).get("check_cmd")
        if task is None or task.get("direct") or not cmd:
            cli.die(f"usage: mates check {n} -- <cmd> (this task has no check to reuse)")
    # Qwen can edit the files mid-check only while qwen runs in its pane: a crashed, failed or
    # closed pane's work stays checkable (a lead checked a pane that died of a segfault).
    hit = cli._find(root, state, q)
    live = hit is not None and hit[1] != "failed" and \
        cli._tmux_out("display", "-p", "-t", hit[0], "#{" + cli.QWEN_LIVE + "}").strip() == "1"
    if live and cli.busy(q, db, hit[0]):
        cli.die(f"Qwen pane {n} is busy (OpenCode is replying): Qwen could edit the files mid-check; wait for it")
    task = q.get("task")
    try:
        if task is None:  # Wai's own work with Qwen
            base = git_lead(root, "merge-base", "HEAD", f"refs/heads/{q['branch']}").stdout.strip()
            task = q["task"] = cli._task(base, direct=True)
        base = include.base_of(task)  # the lead's HEAD, plus any files sent with --include
        tree = cli.snapshot(root, n, base)
        code, output = cli.run_check(root, state, n, tree, base, cmd)  # cli's name: tests patch it
    except GitError as e:
        cli.die(f"git failed on Qwen worktree {n}: {e}")
    except fsutil.UnsafeDir as e:
        cli.die(f"refusing to check: {e}")
    print(f"check exit {code} on tree {tree[:12]}")
    for line in output.splitlines()[-cli.CHECK_TAIL:]:
        print(line)
    if code == 0 and (gone := missing_tool(output)):
        print(f"mates: the check exited 0, but its output says something is missing: {gone!r}. It "
              "may have tested nothing; see that it really ran before you merge", file=sys.stderr)
    fields = {"checked_tree": tree, "check_cmd": cmd} if code == 0 else {"checked_tree": None}
    task.update(fields)

    def apply(e):  # this task's check fields only; a direct task is attached if still none
        if e.get("task") is None:
            e["task"] = task
        elif e["task"].get("id") == task["id"]:
            e["task"].update(fields)
    cli._change(root, n, apply)
    return code


# A diff longer than this prints in parts. Claude Code shows a lead only the head of a long tool
# output (a 2 KB preview, and it cuts what it keeps near 30,000 characters), so the lead would
# read less than mates recorded as read. 25,000 leaves room under that cut for the stat, the
# flags and the part line.
DIFF_PART_CHARS = 25000


def _diff_parts(text, limit):
    """`text` cut into parts of at most `limit` characters, at line ends (a longer line is
    cut mid-line). Always at least one part."""
    parts, cur, size = [], [], 0
    for whole in text.splitlines(keepends=True):
        line = whole
        while len(line) > limit:
            if cur:
                parts.append("".join(cur))
                cur, size = [], 0
            parts.append(line[:limit])
            line = line[limit:]
        if size + len(line) > limit and cur:
            parts.append("".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += len(line)
    if cur or not parts:
        parts.append("".join(cur))
    return parts


def _binary_paths(numstat):
    """Paths git counts as binary in `diff --numstat -z` output (`-\t-\t<path>\\0`)."""
    return [rec.split("\t", 2)[2] for rec in numstat.split("\0") if rec.startswith("-\t-\t")]


def _hooks_path(root):
    """The repo's own core.hooksPath, or None. Every git call of mates carries
    `-c core.hooksPath=/dev/null`, which a plain `git config` answers: its scope is "command"."""
    out = git_lead(root, "config", "--type=path", "--show-scope", "--get-all", "core.hooksPath",
                   check=False).stdout
    own = [v for scope, _, v in (x.partition("\t") for x in out.splitlines()) if scope != "command"]
    return own[-1] if own else None


def _proof_copies(root, n, tree, base):
    """The changed paths whose file in `tree` is byte for byte the lead's proof file of the same
    name (`.mates/proofs/`, which Qwen cannot write). A link or an executable file is none."""
    folder = Path(root) / ".mates" / "proofs"
    if not folder.is_dir():
        return set()
    mine, out = {}, set()
    for f in folder.rglob("*"):
        mine.setdefault(f.name, []).append(f)

    def is_mine(f, blob):
        data = f.read_bytes() if f.is_file() else None
        return data is not None and blob == hashlib.sha1(
            b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()  # git's own id

    raw = git_safe(root, n, "diff", "--raw", "--no-abbrev", "--no-renames", "-z", base, tree,
                   attrs=base).stdout.split("\0")
    for meta, path in zip(raw[::2], raw[1::2], strict=False):  # ":100644 100644 <old> <new> M"
        _, mode, _, blob, _ = meta.split()
        if mode == "100644" and any(
                is_mine(f, blob) for f in mine.get(path.rpartition("/")[2], ())):
            out.add(gitsafe.lossy(path))
    return out


def _snapshot_diff(root, n, task):
    """(tree, full diff, stat, numstat, guard flags) for Qwen worktree n's snapshot against the
    task's base (with the files sent with --include). Raises GitError."""
    base = include.base_of(task)
    tree = cli.snapshot(root, n, base)
    # --text: a binary-looking file still shows its bytes (attributes come from base anyway)
    full = git_safe(root, n, "diff", "--text", "--no-color", "--no-renames", base, tree, attrs=base).stdout
    stat_ = git_safe(root, n, "diff", "--no-color", "--no-renames", "--stat", base, tree, attrs=base).stdout
    numstat = git_safe(root, n, "diff", "--no-color", "--no-renames", "--numstat", "-z", base, tree,
                       attrs=base).stdout
    hooks = _hooks_path(root)
    if hooks and os.path.isabs(hooks) and Path(hooks).resolve().is_relative_to(Path(root)):
        hooks = str(Path(hooks).resolve().relative_to(Path(root)))  # an absolute path inside the repo
    flags = guard.guard_flags(full, task["files"], hooks_path=hooks,
                              runtime_files=runtime.runtime_files(root, base),
                              binary_paths=[gitsafe.lossy(x) for x in _binary_paths(numstat)],
                              generated=guard.generated_patterns(root),
                              proofs=_proof_copies(root, n, tree, base))
    return tree, full, stat_, numstat, flags


def why_unread(root, n, task, then):
    """Why `then` (merge) is refused when the lead has not read the diff of the checked snapshot,
    with the commands to run, in order. The lead's last diff may be of other files than the ones
    checked: a merge refused with only "run mates diff first" was tried three times after a diff
    (the retro for 2026-12-23), as the files had changed since the check."""
    checked, seen = task["checked_tree"], task.get("diff_parts") or {}
    try:
        now = cli.snapshot(root, n, include.base_of(task))
        names = [] if now == checked else git_safe(
            root, n, "diff", "--name-only", "-z", "--no-renames", checked, now).stdout.split("\0")
    except GitError:
        now, names = checked, []
    if now != checked:
        files = [cli.shown(gitsafe.lossy(x)) for x in names if x]
        more = f" and {len(files) - 5} more" if len(files) > 5 else ""
        steps = [f"mates check {n}", f"mates diff {n}", then]
        if task.get("diffed_tree") == now:  # the lead read exactly what is there now
            del steps[1]
        return (f"Qwen worktree {n} changed since the check ({', '.join(files[:5])}{more}), so the "
                f"checked snapshot {checked[:12]} is not what is there now. Run, in this order: "
                + ", ".join(steps))
    left = [k for k in range(1, (seen.get("total") or 0) + 1) if k not in seen["seen"]]
    if seen.get("tree") == checked and left:
        parts = ", ".join(f"mates diff {n} --part {k}" for k in left)
        return (f"the diff has {seen['total']} parts and you have not read every one. Nothing "
                f"changed since the check. Run: {parts}, then {then}")
    old = seen.get("tree")
    return (f"run mates diff {n} first, then {then}: the lead must read the diff of exactly what "
            f"merges. Nothing changed since the check"
            + (f", but the diff you read was of an older snapshot, {old[:12]}" if old else ""))


def diff(args):
    p = cli._parser("diff", "mates diff N [--part K]")
    p.add_argument("n", type=int)
    p.add_argument("--part", type=int, default=1)
    a = p.parse_args(args)
    root = cli._lead_root()
    state = cli._load(root)
    q = cli._qentry(state, a.n)
    task = q.get("task")
    if not task:
        cli.die(f"Qwen pane {a.n} has no open task (mates check N -- <cmd> opens one for Wai's own work)")
    try:
        tree, full, stat_, numstat, flags = _snapshot_diff(root, a.n, task)
    except GitError as e:
        cli.die(f"git failed on Qwen worktree {a.n}: {e}")
    parts = _diff_parts(full, cli.DIFF_PART_CHARS)  # cli's name: tests patch it
    if not 1 <= a.part <= len(parts):
        cli.die(f"this snapshot's diff has {len(parts)} part(s); no part {a.part}")
    seen = task.get("diff_parts") or {}
    if seen.get("tree") != tree or seen.get("total") != len(parts):
        seen = {"tree": tree, "total": len(parts), "seen": []}  # a new snapshot starts the parts over
    seen["seen"] = sorted({*seen["seen"], a.part})
    # The stat and flags come first: a long output may reach the lead cut short, and these are what
    # it must not miss. Qwen wrote these files: escapes made visible, as for check output.
    if a.part == 1:
        print(gitsafe.lossy(stat_).rstrip("\n"))
        print("flags: " + (", ".join(flags) if flags else "none"))
        for path, line in guard.owner_quote_lines(full):  # read each against the brief
            print(cli.shown(gitsafe.lossy(f"{path}: {line[:200]}")))
    if len(parts) > 1:
        print(f"--- diff part {a.part} of {len(parts)} (snapshot {tree[:12]}); the next: mates diff {a.n} --part "
              f"{a.part % len(parts) + 1}; the diff counts as read only after every part")
    sys.stdout.write(cli.shown(gitsafe.lossy(parts[a.part - 1])))
    if task.get("checked_tree") and task["checked_tree"] != tree:
        print(f"mates: this is not the checked snapshot ({task['checked_tree'][:12]}); run mates check {a.n} again",
              file=sys.stderr)
    done = len(seen["seen"]) == len(parts)

    def apply(e):
        e["task"].update(diff_parts=seen, flags=flags)
        if done:
            e["task"].update(diffed_tree=tree)
        elif e["task"].get("diffed_tree") != tree:
            e["task"].update(diffed_tree=None)
    cli._change(root, a.n, apply, task_id=task["id"])
    return 0
