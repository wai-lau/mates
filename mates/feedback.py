"""Where mates fights its leads: the feedback log and `mates feedback`.

`~/.claude/mates/feedback.jsonl` (next to the audit log, outside the repo) holds one JSON line per
refusal a lead hit (written by `cli.die`) and per `mates feedback` report. The daily retro reads
the day's rows and offers fixes. A row: {"ts", "repo", "kind": "refusal" | "lead", "cmd", "text"}
plus "fix" on a lead row. Only the command name is kept, never its other arguments.
"""
import argparse
import contextlib
import datetime
import json
import subprocess
from pathlib import Path

ROWS_MAX = 60  # the retro prompt carries at most this many rows a day (the newest)
_current = {"cmd": None}


def path():
    import cli  # lazy: cli imports this module; tests move cli.LOG and this log moves with it
    return Path(cli.LOG).parent / "feedback.jsonl"


def current(cmd):
    """main() records the running command here, so `die` knows which one refused."""
    _current["cmd"] = cmd
    return cmd


def _repo():
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                           timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _append(row):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def refusal(msg, open_commands):
    """Log a refusal by a lead-run command. Never raises: a failed write must not change `die`."""
    cmd = _current["cmd"]
    if cmd and cmd not in open_commands:
        with contextlib.suppress(Exception):  # best effort
            _append({"ts": _now(), "repo": _repo(), "kind": "refusal", "cmd": cmd,
                     "text": str(msg)})


def feedback_cmd(args):
    p = argparse.ArgumentParser(prog="mates feedback", usage='mates feedback "<what fought you>" '
                                '[--fix "<the change you would want>"]')
    p.add_argument("text")
    p.add_argument("--fix", default="")
    a = p.parse_args(args)
    try:
        _append({"ts": _now(), "repo": _repo(), "kind": "lead", "cmd": "feedback", "text": a.text,
                 "fix": a.fix})
    except OSError as e:
        import cli
        cli.die(f"cannot write the feedback log: {e}", 3)
    print("feedback saved: the next retro will read it")
    return 0


def day_rows(day):
    """The log's rows dated `day` (UTC), newest ROWS_MAX of them, as JSON lines."""
    rows = []
    try:
        lines = path().read_text().splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and str(r.get("ts", ""))[:10] == day:
            rows.append(r)
    return rows[-ROWS_MAX:]
