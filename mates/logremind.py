"""The hook that reminds a lead to log its work: `launch` gives it to every lead that mates starts,
and Claude Code runs it at each prompt. When the lead has written 100,000 more tokens since the
repo's last log entry, it prints one line, which the lead reads with that prompt. The nightly review
judges the work by the log alone, and some long days had no entry at all (owner's yes, 2026-12-26).

It must never get in the way of a prompt: on any error, or after LIMIT_S, it says nothing and exits
0. A lead's transcript can pass 200 MB, so it reads only what was added since the last prompt."""
import contextlib
import json
import os
import re
import shlex
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

EVERY = 100_000  # tokens written per reminder
LIMIT_S = 2
MAX_READ = 64 << 20  # more than this since the last prompt is skipped, not read
LOG_TAIL = 256 << 10  # the repo's last entry is looked for in this much of the log
TOLD = "told.jsonl"  # each reminder given, next to the counts
KEEP_S = 30 * 86400  # the count of a conversation not used for this long goes


def command(script=__file__):
    """The hook's shell command. `|| true`: python3 exits 2 when it cannot open the script (a moved
    checkout), and with exit code 2 Claude Code drops the prompt that was typed."""
    return f"python3 {shlex.quote(os.path.abspath(script))} 2>/dev/null || true"


COMMAND = command()


def settings():
    """What `claude --settings` needs to run the hook; it adds to the hooks in ~/.claude."""
    hook = {"type": "command", "command": COMMAND, "timeout": 5}
    return {"hooks": {"UserPromptSubmit": [{"hooks": [hook]}]}}


def _epoch(stamp):
    return datetime.fromisoformat(stamp).timestamp()


def _last_entry(log, root):
    """When the repo's newest log row that is the lead's own work was written, or 0."""
    import logrec
    with open(log, "rb") as f:
        f.seek(max(0, os.fstat(f.fileno()).st_size - LOG_TAIL))
        lines = f.read().splitlines()
    for line in reversed(lines):
        try:
            r = json.loads(line)
            if r["repo"] == root and r.get("event") not in logrec.AUTO_EVENTS:
                return _epoch(r["ts"])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return 0


def _replies(chunk, since):
    """(id, output tokens) of each line of a main-chat reply written after `since`."""
    for line in chunk.splitlines():
        if b'"output_tokens"' not in line:
            continue
        try:
            r = json.loads(line)
            if r["type"] == "assistant" and not r.get("isSidechain") \
                    and _epoch(r["timestamp"]) > since:
                yield r["message"]["id"], int(r["message"]["usage"]["output_tokens"])
        except (ValueError, KeyError, TypeError):
            continue


def _save(path, st):
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, path)


def _start(path, size, entry):
    """A conversation seen for the first time: count from here."""
    path.parent.mkdir(parents=True, exist_ok=True)
    for old in path.parent.glob("*.json"):
        if old.stat().st_mtime < time.time() - KEEP_S:
            old.unlink()
    _save(path, {"at": size, "tokens": 0, "told": 0, "entry": entry, "last": [None, 0]})


def remind(hook, root, log):
    """The line for the lead, or None. The count is kept per conversation, next to the log."""
    sid = hook["session_id"]
    if not re.fullmatch(r"[\w-]{8,64}", sid):
        return None
    path, talk = log.parent / "log-remind" / f"{sid}.json", hook["transcript_path"]
    size = os.stat(talk).st_size
    entry = _last_entry(log, root) if log.exists() else 0
    try:
        st = json.loads(path.read_text())
        at, last = st["at"], dict([st["last"]])
    except (OSError, ValueError, KeyError, TypeError):
        return _start(path, size, entry)
    if not at <= size <= at + MAX_READ:
        _save(path, {**st, "at": size})
        return None
    # Saved as read before reading: a read that runs out of time is not tried again next time.
    _save(path, {**st, "at": size})
    with open(talk, "rb") as f:
        f.seek(at)
        chunk = f.read(size - at)
    chunk = chunk[:chunk.rfind(b"\n") + 1]  # a line still being written waits for the next prompt
    if entry > st["entry"]:
        st |= {"entry": entry, "tokens": 0, "told": 0}
    for mid, n in _replies(chunk, st["entry"]):  # one reply is several lines with the same id
        st["tokens"] += max(0, n - last.get(mid, 0))
        last[mid] = max(n, last.get(mid, 0))
        st["last"] = [mid, last[mid]]
    marks = st["tokens"] // EVERY
    due, st["told"] = marks > st["told"], max(marks, st["told"])
    _save(path, {**st, "at": at + len(chunk)})
    if not due:
        return None
    with open(path.parent / TOLD, "a") as f:  # the retro tells a missed one from an ignored one
        f.write(json.dumps({"at": time.time(), "repo": root, "tokens": st["tokens"]}) + "\n")
    return (f"[mates] You have written {st['tokens'] // 1000}k tokens since this project's last "
            'log entry. Log each piece of work that is done: `mates log-route claude-self "<what>" '
            '"<why it did not go to Qwen>" --why <choice>`. The nightly review sees only the log. '
            "Answer the prompt first; the reminder needs no mention.")


def _late(*_):
    raise TimeoutError


def main(text=None):
    # Every error is dropped by design: a reminder is never worth one in front of a prompt.
    with contextlib.suppress(Exception):
        signal.signal(signal.SIGALRM, _late)
        signal.setitimer(signal.ITIMER_REAL, LIMIT_S)
        hook = json.loads(sys.stdin.read() if text is None else text)
        log = Path.home() / ".claude" / "mates" / "log.jsonl"
        line = remind(hook, os.environ["MATES_ROOT"], log)
        signal.setitimer(signal.ITIMER_REAL, 0)
        if line:
            print(line)
    signal.setitimer(signal.ITIMER_REAL, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
