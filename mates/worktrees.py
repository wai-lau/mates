"""`mates worktrees`: the finished worktrees of the repos in ~/src, and with --remove their end
(owner rule, 2026-12-22: a finished worktree goes at once, whoever made it). The nightly run
removes them, so that no chat has to remember it.

Finished is only what every check in why_kept() lets through. Its branch stays, and so does any
worktree that git itself will not remove without --force. A failed check keeps it."""
import contextlib
import functools
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import chats
import cli

QUIET_S = 24 * 3600  # nothing in it changed for so long: a new one has no work of its own yet
LOG = Path.home() / ".claude" / "mates" / "worktrees.jsonl"
UNITS = Path.home() / ".config" / "systemd" / "user"
# Ignored files that a tool makes again; any other ignored file may be the only copy
MADE = re.compile(r"(?:.*/)?(?:node_modules|vendor|\.?venv|__pycache__|\.pytest_cache|\.ruff_cache|"
                  r"\.mypy_cache|\.svelte-kit|dist|build|coverage|graphify-out)/.*|.*\.pyc")
PRS = 1000  # pull requests read per repo


class Unknown(Exception):
    """A check that gave no answer."""


def _out(*argv, cwd):
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL,
                           env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Unknown(f"{argv[0]} failed: {e}") from e
    if r.returncode:
        raise Unknown(chats._line(f"{argv[0]} {argv[1]} failed: {r.stderr}", 160))
    return r.stdout


def repos():
    """The checkouts in ~/src and one folder below it, but for private folders."""
    found = [*chats.src().glob("*/.git"), *chats.src().glob("*/*/.git")]
    return sorted({g.parent.resolve() for g in found
                   if g.is_dir() and not chats.private(g.parent)})


def linked(repo):
    """[(path, branch or None, locked)] of the repo's worktrees but the checkout itself."""
    out = []
    for block in _out("git", "worktree", "list", "--porcelain", cwd=repo).strip().split("\n\n")[1:]:
        has = dict(line.partition(" ")[::2] for line in block.split("\n"))
        branch = has.get("branch", "").removeprefix("refs/heads/") or None
        out.append((Path(has["worktree"]), branch, "locked" in has))
    return out


def _in_use():
    """The folders that running processes sit in, and those above them."""
    out = set()
    for p in Path("/proc").glob("[0-9]*/cwd"):
        with contextlib.suppress(OSError):
            at = Path(os.readlink(p))
            out |= {at, *at.parents}
    return out


def _requests(repo):
    """{branch: [(state, head)]} of the pull requests, also those to the project it is a fork of."""
    out = {}
    for p in json.loads(_out("gh", "pr", "list", "--state", "all", "--limit", str(PRS), "--json",
                             "headRefName,state,headRefOid", cwd=repo)):
        out.setdefault(p["headRefName"], []).append((p["state"], p["headRefOid"]))
    return out


def why_kept(path, branch, locked, busy, prs):
    """None for a finished worktree, else the first reason to keep it. The slow checks come last."""
    if path.name.startswith("mates-"):
        return "mates' own"
    if locked or branch is None:
        return "locked" if locked else "on no branch"
    if not path.is_dir():
        return "its folder is gone: git worktree prune"
    if path in busy:
        return "a process sits in it"
    units = (u.read_text(errors="replace") for u in UNITS.glob("*.*") if u.is_file())
    if any(str(path) in text.replace("%h", str(Path.home())) for text in units):
        return "a timer or service uses it"
    git = Path(_out("git", "rev-parse", "--absolute-git-dir", cwd=path).strip())
    if time.time() - (git / "logs" / "HEAD").stat().st_mtime < QUIET_S:
        return "made or committed to in the last day"
    head = _out("git", "rev-parse", "HEAD", cwd=path).strip()
    mine = prs().get(branch, [])
    if any(state == "OPEN" for state, _ in mine):
        return "its pull request is open"
    if ("MERGED", head) not in mine:
        left = _out("git", "cherry", _main_branch(path), head, cwd=path).count("+ ")
        if left:
            return f"{left} commits are not on origin's main branch"
    lines = _out("git", "status", "--porcelain", "--ignored=matching", cwd=path).splitlines()
    if any(not line.startswith("!!") for line in lines):
        return "changed or untracked files"
    if own := [line[3:] for line in lines if not MADE.fullmatch(line[3:])]:
        return f"ignored files that may be the only copy: {', '.join(own[:3])}"
    return None


def _main_branch(path):
    """What origin calls its main branch; a repo that was not cloned may not know."""
    names = [f"refs/remotes/origin/{n}" for n in ("HEAD", "main", "master")]
    known = _out("git", "for-each-ref", "--format=%(refname)", *names, cwd=path).split()
    return next((n for n in names if n in known), names[0])


def _remove(repo, path, branch):
    head = _out("git", "rev-parse", "HEAD", cwd=path).strip()
    _out("git", "worktree", "remove", str(path), cwd=repo)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(json.dumps({"ts": datetime.now(UTC).isoformat(timespec="seconds"),
                            "repo": str(repo), "worktree": str(path), "branch": branch,
                            "head": head}) + "\n")


def sweep(remove, everything=False, say=print):
    """Name the finished worktrees, or remove them; with `everything` also why the rest stay."""
    n, busy = 0, _in_use()
    for repo in repos():
        prs = functools.cache(functools.partial(_requests, repo))
        try:
            found = linked(repo)
        except Unknown as e:
            say(f"{repo}: {e}")
            continue
        for path, branch, locked in found:
            try:
                why = why_kept(path, branch, locked, busy, prs)
                if why is None and remove:
                    _remove(repo, path, branch)
            except (Unknown, OSError, ValueError) as e:
                why = str(e)
            if why is None:
                n += 1
                say(f"{'removed' if remove else 'finished'}: {path} (branch {branch} stays)")
            elif everything:
                say(f"kept: {path}: {why}")
    return n


def command(args):
    p = cli._parser("worktrees", "mates worktrees [--remove] [--all]")
    p.add_argument("--remove", action="store_true", help="remove the finished ones; branches stay")
    p.add_argument("--all", action="store_true", help="also say why each other one stays")
    a = p.parse_args(args)
    if not sweep(a.remove, a.all):
        print("no finished worktrees")
    return 0


def nightly():
    """What the nightly run does: never in the way of the rest of it."""
    try:
        sweep(True, say=lambda line: print(f"worktrees: {line}"))
    except Exception as e:  # the retro goes on
        print(f"worktrees: {e}", file=sys.stderr)
