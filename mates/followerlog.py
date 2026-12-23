"""Follower rows in the audit log, beyond one start and one close: a token count added to a close
already logged, a resumed run's own start row, closes that do not fit their start, and starts that
have probably finished (all from the retro for 2026-12-22)."""
import re
import sys
import time
from pathlib import Path

import cli
import logrec

STALE_START_S = 3 * 3600  # an open start older than this has probably finished
# Words that say nothing about which task a row is for.
COMMON = {"the", "and", "for", "with", "from", "opus", "sonnet", "haiku", "fable", "fix", "fixed",
          "fixes", "review", "reviewed", "done", "accepted", "tokens"}


def start_row(recs, task_id):
    """The follower start `task_id` in `recs`, or None."""
    return next((r for r in recs if r.get("task_id") == task_id and r.get("outcome") == "started"
                 and r.get("route") == "claude-subagent"), None)


def _closes(recs, start_id):
    return [r for r in recs if r.get("for_task") == start_id and r.get("route") == "claude-subagent"
            and r.get("outcome") != "started"]


def refuse_second_close(recs, start_id):
    """A start is closed once. A second close counted the work twice, and hid that a resumed run
    never held a slot (one start was closed 5 times on 2026-12-22)."""
    closes = _closes(recs, start_id) if start_row(recs, start_id) else []
    if closes:
        cli.die(f"follower start {start_id} is already closed (row {closes[-1].get('task_id')}); "
                f"nothing logged. To add its token count: mates log-tokens {start_id} N. For a "
                "resumed run, log its own start first: log-route claude-subagent ... --outcome "
                f"started --resumes {start_id}")


def check_resumes(a, mine):
    """`--resumes ID` on a follower start: the start of the run being resumed, in this repo and
    closed. The new start takes that one's model when it names none."""
    if a.route != "claude-subagent" or a.outcome != "started":
        cli.die("--resumes goes with a follower start: log-route claude-subagent ... "
                "--outcome started --resumes ID")
    first = start_row(mine, a.resumes)
    if first is None:
        cli.die(f"--resumes {a.resumes}: no follower start with that id in this repo")
    if not _closes(mine, a.resumes):
        cli.die(f"--resumes {a.resumes}: that start is still open, so it still holds its slot; "
                "close it when this run ends")
    a.model = a.model or first.get("model")


def _words(text):
    return set(re.findall(r"[a-z0-9#]{3,}", (text or "").lower())) - COMMON


def warn_other_task(summary, start):
    """A close whose summary shares no word with its start's may close the wrong row (22 of 167
    closes up to 2026-12-22, most of them for another task or for tokens only)."""
    if start and _words(start.get("summary")) and not _words(summary) & _words(start["summary"]):
        print(f"mates: this close's summary shares no word with its start {start['task_id']} "
              f"({cli.shown(start['summary'][:80])}); check that --for names the right row",
              file=sys.stderr)


def stale_starts(recs, now=None):
    """One sentence naming each open start over STALE_START_S old and how to close it, or ""."""
    now = time.time() if now is None else now
    old = []
    for r in logrec.open_followers(recs):
        age = now - (logrec.epoch(r.get("ts")) or now)
        if age > STALE_START_S:
            old.append(f"{Path(r.get('repo') or '?').name} {r.get('task_id')} ({age / 3600:.1f} h)")
    if not old:
        return ""
    return (f" Probably finished, as open over {STALE_START_S // 3600} h: {', '.join(old)}. If it "
            'has ended, close it from its own repo: mates log-route claude-subagent "<what came '
            'back>" "<why>" --for <id>.')


def log_tokens(args):
    """mates log-tokens ID N: put a follower's token count in its close row, in place."""
    p = cli._parser("log-tokens", "mates log-tokens ID N")
    p.add_argument("id", help="the follower's start row, or the row that closed it")
    p.add_argument("tokens", type=int, help="the follower's tokens (from its completion notice)")
    a = p.parse_args(args)
    if a.tokens <= 0:
        cli.die("the token count must be above 0")
    root = cli._lead_root()

    def pick(recs):
        mine = [r for r in recs if r.get("repo") == root]
        hits = _closes(mine, a.id) or [r for r in mine if r.get("task_id") == a.id
                                       and r in _closes(mine, r.get("for_task"))]
        if not hits:
            cli.die(f"no follower close for {a.id} in this repo; close it with log-route --for "
                    f"{a.id} --worker-tokens {a.tokens}")
        row = hits[-1]
        if isinstance(row.get("worker_tokens"), int) and row["worker_tokens"] > 0:
            cli.die(f"row {row['task_id']} already has {row['worker_tokens']} worker tokens; "
                    "nothing changed")
        return row

    row = logrec.amend(cli.LOG, pick, {"worker_tokens": a.tokens}, drop=("tokens_why",))
    print(f"row {row['task_id']} now has {a.tokens} worker tokens")
    return 0
