"""Follower rows in the audit log, beyond one start and one close: a token count added to a close
already logged, a resumed run's own start row, closes that do not fit their start, and starts that
have probably finished (all from the retro for 2026-12-22)."""
import os
import re
import sys
import time
from pathlib import Path

import cli
import logrec
import overline
import ownwork
import usage

POLL_S = 60  # between two looks of `mates followers --wait`; the usage cache is no fresher
STALE_START_S = 3 * 3600  # an open start older than this has probably finished
# Words that say nothing about which task a row is for.
COMMON = {"the", "and", "for", "with", "from", "opus", "sonnet", "haiku", "fable", "fix", "fixed",
          "fixes", "review", "reviewed", "done", "accepted", "tokens"}


def switch_now(root):
    """The `mates followers` switch as a follower or self row records it: on, off or endgame, the
    day (1-7) of the usage week (the retro for 11-18 could not tell whether two followers were
    allowed), and a pace snooze when one is on (the retro for 2026-12-23 read rows
    written under a lifted rule as the switch contradicting itself). With it the followers `open` in
    every repo and the slots `free` at that moment, before this row, and `held`: why none was free
    though the switch was on (the retro for 2026-12-26 could not tell why no follower ran). `kept`
    names the projects a slot was kept for, and `own` says that the count is for work the chat chose
    itself (the retro for 2026-12-28 read 1 free of 2 with none open). `own_since` is when `mates
    own` allowed that work, and `own_step` marks a step of the ladder, which the pace line does not
    hold back (the retro for 2026-12-29 could not tell work that the switch overtook from work that
    should not have begun)."""
    import panes  # lazy: panes imports this module
    h = usage.read()
    rec = {"state": "endgame" if h.get("endgame") else "on" if h.get("on") else "off",
           "day": h.get("day")}
    if h.get("followers") is not None:
        slots = panes.follower_slots(h, root=root)
        rec |= {"max": slots["max"], "open": sum(map(len, slots["open"].values())),
                "free": slots["followers"],  # max: how many could run at once
                "own": bool(slots.get("own"))}
        if work := slots.get("own_work"):
            rec["own_since"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(work["since"]))
            if work["event"]:
                rec["own_step"] = True
        if slots.get("kept"):
            rec["kept"] = slots["kept"]
        if h.get("on") and not slots["followers"]:
            rec["held"] = usage.closed_why(slots)
    # the retro for 12-10 could not tell whether Claude-first was in force for a follower row
    if h.get("claude_first") is not None:
        rec["claude_first"] = h["claude_first"]
    if isinstance(h.get("left"), (int, float)):
        rec["under_pace"] = round(h["left"], 1)  # % of the week's usage under the pace line
    if h.get("snoozed_until"):
        rec["snoozed_until"] = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                             time.gmtime(h["snoozed_until"]))
    if "why" in h:
        rec["why"] = h["why"]
    return rec


def refuse_start(a, root):
    """A follower start is refused, nothing logged, without --model or with no slot free across
    every repo (panes.follower_slots: off, day 1, a full window, or every slot taken by open
    starts). True when it is a review that goes over the pace line (overline.py)."""
    import panes  # lazy: panes imports this module
    if not a.model:
        cli.die("a follower start needs --model NAME (the follower's model, such as haiku, "
                "sonnet or opus); nothing logged")
    slots = panes.follower_slots(usage.read(), root=root, starting=root)
    if overline.start(a, slots):
        return True
    why = usage.closed_why(slots)
    if slots.get("own"):
        ownwork.asks(os.environ.get("CLAUDE_CODE_SESSION_ID"), why is not None)
    if why is not None:
        # only when open starts hold the slots does closing a finished one help
        stale = stale_starts(panes._records() or []) if slots.get("on") else ""
        cli.die(f"no Claude follower may start now ({why}); nothing logged. Give this work to "
                f"Qwen or do it yourself, or wait for a slot in the background (mates "
                f"followers --wait).{stale}", 1)
    return False


def followers(args):
    """Whether one more Claude follower may start now (usage.py, less the followers open in every
    repo: panes.follower_slots): prints why; exit 0 yes, 1 no. `--wait` looks once a minute until
    one may (two leads asked by hand, turn after turn, on 2027-01-01)."""
    p = cli._parser("followers", "mates followers [--wait [--minutes N]]")
    p.add_argument("--wait", action="store_true", help="return once one may start, exit 0; exit 1 "
                   "at the limit, or at once when this chat's own work may not go on")
    p.add_argument("--minutes", type=int, default=60, help="the limit of --wait (60)")
    a = p.parse_args(args)
    if a.minutes < 1:
        cli.die("--minutes is 1 or more")
    end = time.monotonic() + a.minutes * 60
    while True:
        h, free = _follower_look()
        left = end - time.monotonic()
        if free or not a.wait or h.get("stop") or left <= 0:
            break
        time.sleep(min(POLL_S, left))
    if a.wait and not free and not h.get("stop"):
        print(f"No Claude follower could start in {a.minutes} minutes.")
    reviews, mine = overline.says(h), (h.get("reviews") or {}).get("mine")
    print((reviews if mine else "") + usage.report(h) + usage.whose(h) + ("" if mine else reviews)
          + usage.CLOUD)
    return 0 if free else 1


def _follower_look():
    """(panes.follower_slots, whether a follower may start). Each look asks for a slot for the
    chat's own work, so that no slice over its share takes it first."""
    import panes  # lazy: panes imports this module
    h = panes.follower_slots(usage.read(), root=os.environ.get("MATES_ROOT"))
    if h.get("own"):
        ownwork.asks(os.environ.get("CLAUDE_CODE_SESSION_ID"))
    return h, bool(h["on"] and h.get("followers", 0) > 0)


def start_row(recs, task_id):
    """The follower start `task_id` in `recs`, or None."""
    return next((r for r in recs if r.get("task_id") == task_id and r.get("outcome") == "started"
                 and r.get("route") == "claude-subagent"), None)


def _count(row):
    """Whether a close has a real token count."""
    return isinstance(row.get("worker_tokens"), int) and row["worker_tokens"] > 0


def _closes(recs, start_id):
    return [r for r in recs if r.get("for_task") == start_id and r.get("route") == "claude-subagent"
            and r.get("outcome") != "started"]


def mark_resumed(rec, recs, start_id):
    """The close `rec` of a resumed run gets `tokens_before`, the count its agent had when the run
    before it closed: the notice counts all the agent holds in its context, not what the run added
    (a re-review of one minute read 309k on 2026-12-28, and added 8k)."""
    first = (start_row(recs, start_id) or {}).get("resumes")
    if not first:
        return
    runs = {first} | {r["task_id"] for r in recs if r.get("resumes") == first}
    before = [r["worker_tokens"] for r in recs if r.get("for_task") in runs and _count(r)]
    if before:
        rec["tokens_before"] = before[-1]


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


def warn_unlogged_rework(mine, first_id):
    """A reviewer is resumed because something changed since it closed. With no work logged in
    between, say so (on 2026-12-24 a lead reworked two fixes that way and no row holds the work)."""
    closed = mine.index(_closes(mine, first_id)[-1])
    if any(r.get("route") in ("claude-self", "claude-subagent", "qwen") for r in mine[closed + 1:]):
        return
    print(f"mates: nothing is logged since follower {first_id} closed. If you reworked the change "
          'yourself, log that too: mates log-route claude-self "<what you reworked>" "<why>" '
          "--why few-line. This start's row now holds that work's tokens; next time log the rework "
          "before the resumed start", file=sys.stderr)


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
    """One sentence naming each open start over STALE_START_S old that still holds a slot, and how
    to close it, or "". One past the last day holds none, so closing it frees nothing: six of those,
    up to 27 days old, stood in every refusal (2026-12-28)."""
    now = time.time() if now is None else now
    old = []
    for r in logrec.open_followers(recs, since=now - cli.panes.FOLLOWER_START_MAX_AGE_S):
        age = now - (logrec.epoch(r.get("ts")) or now)
        if age > STALE_START_S:
            old.append(f"{Path(r.get('repo') or '?').name} {r.get('task_id')} ({age / 3600:.1f} h)")
    if not old:
        return ""
    return (f" Probably finished, as open over {STALE_START_S // 3600} h: {', '.join(old)}. If it "
            'has ended, close it from its own repo: mates log-route claude-subagent "<what came '
            'back>" "<why>" --for <id>.')


def _built_on(recs, row):
    """The ids of the closes whose `tokens_before` came from the close `row`: those of later runs
    of the same agent, up to and with the next one that has a count of its own."""
    start = start_row(recs, row.get("for_task")) or {}
    first = start.get("resumes") or start.get("task_id")
    runs = {first} | {r["task_id"] for r in recs if r.get("resumes") == first}
    at, out = next(i for i, r in enumerate(recs) if r is row), []
    for r in recs[at + 1:]:
        if r.get("for_task") in runs and r.get("outcome") != "started":
            out.append(r["task_id"])
            if _count(r):
                break
    return out


def log_tokens(args):
    """mates log-tokens ID N: put a follower's token count in its close row, in place. --why
    replaces a count that is there: the old one stays in the row's `correction`."""
    p = cli._parser("log-tokens", 'mates log-tokens ID N [--why "<why the count there is wrong>"]')
    p.add_argument("id", help="the follower's start row, or the row that closed it")
    p.add_argument("tokens", type=int, help="the follower's tokens (from its completion notice)")
    p.add_argument("--why", help="replace the count that is there, and say why it was wrong")
    a = p.parse_args(args)
    if a.tokens <= 0:
        cli.die("the token count must be above 0")
    root, later, why = cli._lead_root(), [], " ".join((a.why or "").split())

    def pick(recs):
        mine = [r for r in recs if r.get("repo") == root]
        hits = _closes(mine, a.id) or [r for r in mine if r.get("task_id") == a.id
                                       and r in _closes(mine, r.get("for_task"))]
        if not hits:
            cli.die(f"no follower close for {a.id} in this repo; close it with log-route --for "
                    f"{a.id} --worker-tokens {a.tokens}")
        row = hits[-1]
        if _count(row) and not why:
            cli.die(f"row {row['task_id']} already has {row['worker_tokens']} worker tokens; "
                    f'nothing changed. To replace a wrong count: mates log-tokens {a.id} '
                    f'{a.tokens} --why "<why it was wrong>"')
        later[:] = _built_on(mine, row)
        return row

    def fields(row):
        new = {"worker_tokens": a.tokens}
        if _count(row):
            new["correction"] = "; ".join(filter(None, [
                row.get("correction"), f"worker_tokens was {row['worker_tokens']}: {why}"]))
        return new

    row = logrec.amend(cli.LOG, pick, fields, drop=("tokens_why",))
    for tid in later:
        logrec.amend(cli.LOG, lambda recs, tid=tid: next(
            r for r in recs if r.get("repo") == root and r.get("task_id") == tid),
            {"tokens_before": a.tokens})
    print(f"row {row['task_id']} now has {a.tokens} worker tokens"
          + (f"; tokens_before follows in {', '.join(later)}" if later else ""))
    return 0


def log_correct(args):
    """mates log-correct ID "<text>": say in a row of this repo what it got wrong, in place. A
    second row for that counted a task that never happened (the retro for 2026-12-26)."""
    p = cli._parser("log-correct", 'mates log-correct ID "<what is wrong, and what is true>"')
    p.add_argument("id", help="the row's id, as log-route printed it or mates log shows it")
    p.add_argument("text")
    a = p.parse_args(args)
    text, root = " ".join(a.text.split()), cli._lead_root()
    if not text:
        cli.die("the correction is empty")

    def pick(recs):
        hits = [r for r in recs if r.get("repo") == root and r.get("task_id") == a.id]
        if not hits:
            cli.die(f"no row {a.id} in this repo (mates log --repo lists them)")
        return hits[-1]  # a Qwen task's rows share an id: its last one says how it ended

    row = logrec.amend(cli.LOG, pick, lambda r: {
        "correction": "; ".join(filter(None, [r.get("correction"), text]))})
    print(f"row {a.id} ({cli.shown(row['summary'][:60])}) now carries: {row['correction']}")
    return 0
