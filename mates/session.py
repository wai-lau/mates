"""Per-repo mates state, and finding what that state names: tmux panes by tag,
Qwen worktrees, OpenCode sessions and the lead's Claude transcript.

State lives in `~/.claude/mates/sessions/<repo-key>.json`, written atomically
under `flock` on `<repo-key>.lock`. A stored tmux pane id is never trusted:
panes are found by their `@mates=<repo-key>:<n>` option.
"""
import contextlib
import fcntl
import glob
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

import layout
import opencode

PARALLEL_DEFAULT = False  # docs/mates-probe.md: the two-pane test was not passed
STATE_DIR = Path(os.environ.get("MATES_SESSIONS") or Path.home() / ".claude" / "mates" / "sessions")  # tests move it
PROJECTS_DIR = Path.home() / ".claude" / "projects"
EXCLUDES = (".mates/", "/.claude/worktrees/")
STALE_S = 300  # no OpenCode update for this long: a crashed reply stops counting as busy


def repo_key(root):
    """The `~/.claude/projects` rule: every character outside [A-Za-z0-9] becomes `-`."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(root))


def new_state(root):
    return {"root": str(root), "claude_session": None, "claude_title": f"mates {Path(root).name}",
            "parallel": PARALLEL_DEFAULT, "widths": [], "qwens": []}


# --- state file ---------------------------------------------------------------

@contextlib.contextmanager
def _locked(root, mode):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(STATE_DIR / f"{repo_key(root)}.lock", "a") as lk:
        fcntl.flock(lk, mode)
        yield STATE_DIR / f"{repo_key(root)}.json"


def _read(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None


def load(root):
    with _locked(root, fcntl.LOCK_SH) as path:
        return _read(path)


def save(root, state):
    """Write `state` atomically. Never drops entries: a Qwen entry on disk that
    `state` lacks is kept (a pane that is gone is marked closed, not removed),
    and `state["qwens"]` is updated to the merged list."""
    with _locked(root, fcntl.LOCK_EX) as path:
        old = _read(path) or {}
        have = {q["n"] for q in state.get("qwens", [])}
        kept = [q for q in old.get("qwens", []) if q["n"] not in have]
        out = dict(state, qwens=sorted(state.get("qwens", []) + kept, key=lambda q: q["n"]))
        _write(path, out)
    state["qwens"] = out["qwens"]


def update(root, fn):
    """Re-read the saved state under the exclusive lock, let `fn` change it in place, and
    write it back: for a command that worked from an older copy for a while and must
    change one entry without writing its stale copy of the others (the reaper)."""
    with _locked(root, fcntl.LOCK_EX) as path:
        state = _read(path)
        if state is None:
            return None
        fn(state)
        _write(path, state)
        return state


def drop(root, n):
    """Remove Qwen entry `n` from the saved state. Only `mates remove` calls this:
    `save` never drops an entry."""
    with _locked(root, fcntl.LOCK_EX) as path:
        old = _read(path)
        if old is not None:
            _write(path, dict(old, qwens=[q for q in old.get("qwens", []) if q["n"] != n]))


def _write(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


# --- panes by tag ---------------------------------------------------------------

def _tmux(*args):
    return subprocess.run([layout.TMUX, *args], capture_output=True, text=True)


def _tagged(tag):
    """(pane_id, failed) for the first pane in any session whose @mates is `tag`."""
    r = _tmux("list-panes", "-a", "-F", "#{pane_id}\t#{@mates}\t#{@mates-failed}")
    if r.returncode != 0:  # no tmux server: no panes
        return None
    for line in r.stdout.splitlines():
        pid, _, rest = line.partition("\t")
        name, _, failed = rest.partition("\t")
        if name == tag:
            return pid, failed == "1"
    return None


def find_pane(root, n):
    """(pane_id, "ok"|"failed") for Qwen pane `n`, or None when it is gone."""
    hit = _tagged(f"{repo_key(root)}:{n}")
    return None if hit is None else (hit[0], "failed" if hit[1] else "ok")


def find_lead(root):
    hit = _tagged(f"{repo_key(root)}:lead")
    return None if hit is None else hit[0]


def tag_pane(pane_id, root, n):
    """Tag a pane as this repo's pane `n` ("lead" for Claude) and clear any failed mark."""
    for args in (("-t", pane_id, "@mates", f"{repo_key(root)}:{n}"), ("-u", "-t", pane_id, "@mates-failed")):
        r = _tmux("set-option", "-p", *args)
        if r.returncode != 0:  # an untagged live pane would later be marked closed
            raise RuntimeError(f"tmux set-option {' '.join(args)} failed: {r.stderr.strip()}")


def closed_by_wai(root, n):
    """Pane `n` is gone while this repo's lead pane is alive: Wai closed it. With the
    lead gone too (a reboot, the window closed) the pane is only away, and a restore
    must bring it back. A failed pane is still there (find_pane says "failed")."""
    return find_pane(root, n) is None and find_lead(root) is not None


def mark_closed(state, n):
    """Mark entry `n` closed if Wai closed its pane (closed_by_wai). Returns whether
    it was marked."""
    if not closed_by_wai(state["root"], n):
        return False
    for q in state["qwens"]:
        if q["n"] == n:
            q["closed"] = True
            return True
    return False


# --- worktrees --------------------------------------------------------------------

def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


def _add_excludes(root):
    path = Path(_git(root, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude").strip())
    have = path.read_text().splitlines() if path.exists() else []
    missing = [line for line in EXCLUDES if line not in have]
    if missing:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            if have and not path.read_text().endswith("\n"):
                f.write("\n")
            f.write("".join(line + "\n" for line in missing))


def ensure_worktree(root, n):
    """Create or reuse `.claude/worktrees/mates-qwen-<n>` on `mates/qwen-<n>`
    (a new branch starts at the lead's HEAD). Returns (path, branch)."""
    root = Path(root).resolve()
    path, branch = root / ".claude" / "worktrees" / f"mates-qwen-{n}", f"mates/qwen-{n}"
    _add_excludes(root)
    listed = _git(root, "worktree", "list", "--porcelain").splitlines()
    if f"worktree {path}" in listed and path.exists():
        return path, branch
    _git(root, "worktree", "prune")
    if subprocess.run(["git", "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
                      cwd=root, capture_output=True).returncode == 0:
        _git(root, "worktree", "add", "-q", str(path), branch)
    else:
        _git(root, "worktree", "add", "-q", "-b", branch, str(path), "HEAD")
    return path, branch


# --- OpenCode ----------------------------------------------------------------------


# --- Claude ---------------------------------------------------------------------------

LEAD_TOOLS = ("Bash", "Monitor")  # tools whose `command` input the lead runs `mates` through
MATES_CALL = re.compile(r"(?<![\w.-])mates\s+([a-z][a-z-]*)\s+(\d+)(?!\w)")


def _epoch(stamp):
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError):
        return None


def lead_usage(transcript, n, since):
    """What the lead spent after `since` (epoch s), from its transcript (JSONL), as a dict of
    `input`, `cache_write`, `output` and `cache_read` token sums; None when the transcript
    cannot be read. With `n`, only the assistant messages with a tool call whose command runs
    `mates <sub> n` count; with n None, every assistant message does. One API message is
    written as several entries (one per content block) with the same id: its usage counts once
    (largest value per field). Rough by design: other work the lead did while waiting is not
    counted for a pane."""
    usage, hits = {}, set()
    keys = ("input_tokens", "cache_creation_input_tokens", "output_tokens", "cache_read_input_tokens")
    try:
        fh = open(transcript, encoding="utf-8", errors="replace")  # noqa: SIM115 (the open can fail; the with follows)
    except OSError:
        return None
    with fh:
        for line in fh:
            if '"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ts = _epoch(d.get("timestamp")) if isinstance(d, dict) and d.get("type") == "assistant" else None
            if ts is None or ts <= since:
                continue
            msg = d.get("message") or {}
            mid = msg.get("id") or d.get("uuid")
            u = msg.get("usage") or {}
            have = usage.setdefault(mid, dict.fromkeys(keys, 0))
            for k in keys:
                have[k] = max(have[k], int(u.get(k) or 0))
            if n is None:
                hits.add(mid)
            for block in msg.get("content") or []:
                if not isinstance(block, dict) or block.get("type") != "tool_use" \
                        or block.get("name") not in LEAD_TOOLS:
                    continue
                cmd = (block.get("input") or {}).get("command")
                if isinstance(cmd, str) and any(int(m.group(2)) == n for m in MATES_CALL.finditer(cmd)):
                    hits.add(mid)
    return {"input": sum(usage[m]["input_tokens"] for m in hits),
            "cache_write": sum(usage[m]["cache_creation_input_tokens"] for m in hits),
            "output": sum(usage[m]["output_tokens"] for m in hits),
            "cache_read": sum(usage[m]["cache_read_input_tokens"] for m in hits)}


def lead_tokens(transcript, n, since):
    """(lead_tokens, lead_cache_read): lead_usage's input + cache_write + output, and its
    cache_read; (0, 0) when the transcript cannot be read."""
    u = lead_usage(transcript, n, since)
    return (u["input"] + u["cache_write"] + u["output"], u["cache_read"]) if u else (0, 0)


def lead_cost_fields(transcript, n, since):
    """The log fields for the lead's spend (see lead_usage), all None without a transcript."""
    u = lead_usage(transcript, n, since) if transcript else None
    if u is None:
        return dict.fromkeys(("lead_tokens", "lead_cache_read", "lead_input", "lead_cache_write", "lead_output"))
    return {"lead_tokens": u["input"] + u["cache_write"] + u["output"], "lead_cache_read": u["cache_read"],
            "lead_input": u["input"], "lead_cache_write": u["cache_write"], "lead_output": u["output"]}


def transcript_path(root, state):
    """The lead's transcript file: the newest one titled as the state says, else the
    stored conversation; None if neither exists."""
    sid = claude_session(root, state.get("claude_title")) or state.get("claude_session")
    p = PROJECTS_DIR / repo_key(root) / f"{sid}.jsonl" if sid else None
    return p if p is not None and p.exists() else None

def claude_session(root, *titles):
    """The newest transcript under ~/.claude/projects/<repo-key>/ whose last
    custom-title is one of `titles` (follows /clear and resumed forks), or None."""
    files = glob.glob(str(PROJECTS_DIR / repo_key(root) / "*.jsonl"))
    for f in sorted(files, key=os.path.getmtime, reverse=True):
        last = None
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"custom-title"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("type") == "custom-title":
                        last = d.get("customTitle") or ""
        except OSError:
            continue
        if last in titles:
            return Path(f).stem
    return None


# Moved to opencode.py; kept reachable as session.<name> (tests and other modules use them).

_qwen = opencode._qwen
opencode_db = opencode.opencode_db
DB_BUDGET_S = opencode.DB_BUDGET_S
CHATS_BUDGET_S = opencode.CHATS_BUDGET_S
DB_TABLES = opencode.DB_TABLES
_ro = opencode._ro
_data = opencode._data
_completed = opencode._completed
reply_finished = opencode.reply_finished
reply_compaction = opencode.reply_compaction
_last_write = opencode._last_write
last_activity = opencode.last_activity
opencode_session = opencode.opencode_session

def opencode_state(sess, db, since):  # session's STALE_S, read at call time: tests patch it here
    return opencode.opencode_state(sess, db, since, STALE_S)

OPENCODE_CONTINUE = opencode.OPENCODE_CONTINUE
PEOPLE_PARTS = opencode.PEOPLE_PARTS
_opencode_own = opencode._opencode_own
auto_continued = opencode.auto_continued
opencode_mid_reply = opencode.opencode_mid_reply
opencode_usage = opencode.opencode_usage
opencode_models = opencode.opencode_models
opencode_stalls = opencode.opencode_stalls
