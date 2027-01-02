"""The mates audit log: one validated JSON line per task."""
import calendar
import contextlib
import fcntl
import json
import os
import time
from pathlib import Path

FIELDS = ("ts", "repo", "task_id", "summary", "route", "reason", "check", "check_sha", "red_on_base",
          "flags", "attempts", "outcome", "answered_by", "worker_wall_s", "worker_stalled_s",
          # worker_tokens: a Qwen row's OpenCode tokens; on a follower's close (log-route --for),
          # the follower's tokens from its completion notice, or the string "unmeasured"
          "worker_tokens", "compactions",
          "tokens_before",  # a resumed follower's close: worker_tokens at the close before
          "verdict", "lead_tokens", "questions", "updates", "pane", "runtime", "restarted", "event", "n",
          "send_check",  # the command sent with `mates send --check` (check is blanked by a review's clearing)
          # the share of a task's work Qwen completed, 0-100, each part weighed by how hard it was (Wai,
          # 2026-11-18: assign a completion percentage, weighed by difficulty): merge 100, else the lead's
          "qwen_share",
          "model", "for_task",  # a follower's model; the Qwen task a takeover finishes
          "lead_input", "lead_cache_write", "lead_output",  # lead_tokens = their sum
          "followers",  # a follower or self row: the `mates followers` switch when it was logged
          "cause",  # a short reason for a close (escalated/failed/accepted-with-fixes)
          "lead_measure",  # how lead_tokens was measured: since the previous row, since the session began, unmeasured
          "base", "lead_moved",  # a Qwen row: the commit it was sent on; whether the lead's HEAD moved since
          "long_window",  # true when the long-window warning fired (the row spans over an hour)
          "checked",  # the check the lead ran itself before this close (log-route --checked)
          # a chat with an idle pane (chat.py), whose message text is never logged: the message's
          # length in characters, and why it needed Qwen while Claude came first
          "message_chars", "why_qwen",
          "correction",  # what the row got wrong, added later (mates log-correct)
          "resumes",  # a follower start: the start row of the run it resumes (log-route --resumes)
          "review", "over_line",  # a follower start: the pull request; past the line
          "pieces",  # a chat-result row: the pieces the chat finished (also checked, qwen_share)
          "tokens_why",  # a follower close with no token count: why there is none
          "panes_in_use", "cut_off",  # an unload's row: the panes it met; a reply cut off
          "reply_s",  # an interrupt row: seconds since the lead's last message to the pane
          "boot",  # a restart row: the kernel's id of that boot
          "repos",  # a restart row: every repo whose mates has started since that boot
          "back_to_back",  # true: 0 lead tokens, as the row under 30 s before took the window
          "chat_messages",  # a chat-result row: the messages sent since the pane's last one
          "no_qwen",  # true: the owner allows no Qwen in this repo (loadguard.QWEN_NEVER)
          "boxes",  # the ids of the cloud boxes the row rests on (log-route --boxes, boxends.py)
          "why")  # the routing reason from a short list (panes.py:WHY)
PILOT_FIELDS = ("arm", "full_diff_read", "lead_cache_read", "detail", "commit", "tree")
AUTO_EVENTS = {"restart", "idle-close", "windows-unload", "refit"}  # mates' own, not the lead's
REQUIRED = ("repo", "task_id", "summary", "route", "reason", "outcome")
# runtime: a `mates runtime` build; pane: a pane event (idle close); parallel: toggle `mates parallel on|off`
ROUTES = {"qwen", "claude-subagent", "claude-self", "runtime", "pane", "parallel"}
# accepted-with-fixes: Qwen did most of the task and the lead finished it and merged it (owner
# decision, 2026-11-18); not an escalation, which the retro counts against routing to Qwen.
# started: a follower at launch; the row that closes it names it with for_task
OUTCOMES = {"accepted", "accepted-with-fixes", "sent-back", "escalated", "failed", "closed", "started",
            "unsent", "withdrawn"}  # closed: a pane event; unsent: a task discarded before Qwen got it


def validate(rec: dict) -> dict:
    unknown = set(rec) - set(FIELDS) - set(PILOT_FIELDS)
    if unknown:
        raise ValueError(f"unknown log fields: {sorted(unknown)}")
    missing = [k for k in REQUIRED if k not in rec]
    if missing:
        raise ValueError(f"missing log fields: {missing}")
    if rec["route"] not in ROUTES:
        raise ValueError(f"bad route {rec['route']!r}")
    if rec["outcome"] not in OUTCOMES:
        raise ValueError(f"bad outcome {rec['outcome']!r}")
    if rec.get("arm") not in (None, "mates", "solo"):
        raise ValueError(f"bad arm {rec['arm']!r}")
    return rec


@contextlib.contextmanager
def _locked(path):
    """Hold the log's lock: an append must not land between amend's read and its replace."""
    with open(f"{path}.lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        yield


def amend(path, pick, fields, drop=(), new=None):
    """Change one row in place: `pick` gets every row and returns the one to change (or raises);
    `fields` (or what it returns for that row) are set on it and the keys in `drop` removed. When
    `pick` returns None, the row `new` is added, under the same lock, so commands that run at once
    add it only once. Other lines keep their bytes, one that does not parse too. The file is
    replaced whole, so a crash leaves the old one or the new one."""
    path = os.path.realpath(path)
    with _locked(path):
        lines = Path(path).read_bytes().splitlines(keepends=True)
        rows = []
        for i, line in enumerate(lines):
            with contextlib.suppress(ValueError):
                if isinstance(r := json.loads(line), dict):
                    rows.append((i, r))
        row = pick([r for _, r in rows])
        if row is None and new is None:
            raise LookupError("no such row, and none to add")
        if row is None:
            at = len(lines)
            lines.append(b"")
            if at and not lines[at - 1].endswith(b"\n"):
                lines[at - 1] += b"\n"
        else:
            at = next(i for i, r in rows if r is row)
            new = {k: v for k, v in row.items() if k not in drop}
            new |= fields(row) if callable(fields) else fields
        lines[at] = (json.dumps(validate(new), sort_keys=True) + "\n").encode()
        tmp = f"{path}.{os.getpid()}.tmp"
        try:
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
                f.writelines(lines)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
    return new


def append(path, rec: dict) -> None:
    rec = validate(dict(rec))
    rec.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    line = (json.dumps(rec, sort_keys=True) + "\n").encode()
    path = os.path.realpath(path)
    with _locked(path):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)


def write(path, rec: dict) -> None:
    """The one way to add a log line: makes the folder, validates, appends."""
    rec = validate(dict(rec))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    append(path, rec)


def last_ts(path, repo, skip_close_of=None):
    """Epoch seconds of the newest line of `repo` in the log at `path` that measured the lead's
    tokens (a number in lead_tokens, 0 too), or None (no log, no such line). The next log-route
    row counts from there: a line that measured none (a chat, an interrupt, a Qwen start, an
    "unmeasured" row) holds no tokens, so starting at it would lose those before it. Older lines
    have no lead_measure, so lead_tokens decides.
    `skip_close_of`: a Qwen task id whose closing lines (any outcome but sent-back) are passed over."""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            r = json.loads(line)
            if isinstance(r, dict) and r.get("repo") == repo \
                    and isinstance(r.get("lead_tokens"), (int, float)):
                if skip_close_of and r.get("task_id") == skip_close_of and r.get("route") == "qwen" \
                        and r.get("outcome") != "sent-back":
                    continue
                return calendar.timegm(time.strptime(r["ts"], "%Y-%m-%dT%H:%M:%SZ"))
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
    return None


def records(path):
    """Every JSON-object line of the log at `path` (other lines skipped), or None with no log."""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return None
    out = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def epoch(ts):
    """Epoch seconds of a row's `ts`, or None."""
    try:
        return calendar.timegm(time.strptime(ts, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, TypeError, OverflowError):
        return None


def open_followers(rows, since=None):
    """The follower `started` rows in `rows` (claude-subagent, outcome started) that no row closes
    with for_task; with `since` (epoch s), only those logged at or after it."""
    closed = {r.get("for_task") for r in rows}
    out = []
    for r in rows:
        if r.get("route") != "claude-subagent" or r.get("outcome") != "started" \
                or r.get("task_id") in closed:
            continue
        if since is not None and (epoch(r.get("ts")) or 0) < since:
            continue
        out.append(r)
    return out
