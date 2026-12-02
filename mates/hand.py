"""A Qwen the owner launches by hand has the web, so it works in a throwaway worktree, never in
her checkout (owner rule, 2026-12-01): a web page that steered it could otherwise plant a file
(a Makefile, a conftest.py, an .envrc) that runs as her on her next command, unreviewed. The
lead merges that work like a pane's: it is Qwen entry 0 (`mates check 0`, `diff 0`, `merge 0`).

bin/qwen runs this on the host, as `python3 -I hand.py prepare <repo top>`, and mounts the
printed folder in place of the checkout."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run as a script (python3 -I adds no path)

import session

N = 0  # the hand entry's number: panes count from 1
FOLDER, BRANCH = f"mates-qwen-{N}", f"mates/qwen-{N}"  # named as a pane's: gitsafe and others build paths from N


def _git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True, check=True).stdout.strip()


def has_work(path, head):
    """Whether the hand worktree holds work the lead has not merged: changes, or commits HEAD lacks."""
    if _git(path, "status", "--porcelain", "--untracked-files=all"):
        return True
    return _git(path, "rev-list", "--count", f"{head}..HEAD") != "0"


def entry(root):
    root = Path(root)
    return {"n": N, "hand": True, "worktree": str(root / ".claude" / "worktrees" / FOLDER), "branch": BRANCH,
            "opencode_session": None, "closed": True, "task": None, "idle_since": None}


def _record(root):
    """Put entry 0 in the repo's mates state (made if the repo has none), leaving any task on it."""
    def fn(state):
        e = next((q for q in state["qwens"] if q["n"] == N), None)
        if e is None:
            state["qwens"] = sorted(state["qwens"] + [entry(root)], key=lambda q: q["n"])
        else:
            e.update(hand=True, closed=True, worktree=entry(root)["worktree"], branch=BRANCH)
    if session.update(root, fn) is None:
        state = session.new_state(root)
        fn(state)
        session.save(root, state)


def prepare(top):
    """Make or reuse the hand worktree; returns (path, kept): kept is True when it still held
    unmerged work, which then carries on. Otherwise it starts fresh at the HEAD of `top`."""
    top = Path(top).resolve()
    # One hand worktree per repo, in its main checkout (where a lead runs): branches are shared by
    # every linked worktree, so two would fight over mates/qwen-0.
    common = Path(_git(top, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    root = common.parent if common.name == ".git" else top
    path = Path(entry(root)["worktree"])
    session._add_excludes(root)
    head = _git(top, "rev-parse", "HEAD")  # the checkout she launched from
    listed = _git(root, "worktree", "list", "--porcelain").splitlines()
    kept = False
    if f"worktree {path}" in listed and path.is_dir():
        kept = has_work(path, head)
        if not kept:
            _git(path, "reset", "-q", "--hard", head)
    else:
        _git(root, "worktree", "prune")
        _git(root, "worktree", "add", "-q", "-B", BRANCH, str(path), head)
    _record(root)
    return path, kept


def main(argv):
    if len(argv) != 2 or argv[0] != "prepare":
        print("usage: hand.py prepare <repo top>", file=sys.stderr)
        return 2
    try:
        path, kept = prepare(argv[1])
    except subprocess.CalledProcessError as e:
        print(f"hand.py: git {' '.join(e.cmd[3:])} failed: {(e.stderr or '').strip()}", file=sys.stderr)
        return 1
    print(path)
    print("kept" if kept else "fresh")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
