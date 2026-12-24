"""The lead's own work on a Qwen task that has already ended: `mates log-route claude-self ...
--for <task id>`. A fix made after the merge goes back into the merged row, so its outcome and
Qwen's share are what really happened (the retro for 2026-12-23: three tasks stayed "accepted,
share 100" though the lead then corrected Qwen's text by hand)."""
import sys
import time

import cli
import logrec

ASK_S = 60  # a self row this soon after a merge is nearly always a fix to it (10 of 12 so far)
NOT_A_FIX = "none"  # --for none: the row is about something else
MERGED = ("accepted", "accepted-with-fixes")


def _closing_row(recs, root, task_id):
    """The row that ended Qwen task `task_id` in `root`, or None."""
    rows = [r for r in recs if r.get("repo") == root and r.get("task_id") == task_id
            and r.get("route") == "qwen" and r.get("outcome") not in ("started", "sent-back")]
    return rows[-1] if rows else None


def _just_merged(mine):
    """The Qwen task merged in the last ASK_S with no self row since, or None."""
    for r in reversed(mine):
        if r.get("route") == "claude-self":
            return None
        if r.get("route") == "qwen" and r.get("outcome") == "accepted":
            soon = time.time() - (logrec.epoch(r.get("ts")) or 0) < ASK_S
            return r if soon else None
    return None


def check(a, root, mine):
    """The refusals and hints for a row about a Qwen task, before anything is logged. Turns
    `--for none` into no --for."""
    if a.for_task == NOT_A_FIX:
        a.for_task = None
    elif a.route == "claude-self" and not a.for_task and (r := _just_merged(mine)):
        cli.die(f"Qwen task {r['task_id']} ({cli.shown((r.get('summary') or '')[:60])}) was merged "
                "less than a minute ago; nothing logged. If this row is a fix to it, add --for "
                f"{r['task_id']} --share P (the share, 0-100, of the task Qwen completed); if it "
                "is other work, add --for none")
    row = _closing_row(mine, root, a.for_task) if a.for_task else None
    outcome = (row or {}).get("outcome")
    if a.share is not None:
        if outcome not in MERGED:
            cli.die("--share goes with --for <id> of a Qwen task that was merged in this repo; "
                    "nothing logged")
        if not 0 <= a.share <= 100:
            cli.die("--share is a percentage, 0 to 100")
    elif outcome == "accepted":
        cli.die(f"task {a.for_task} is logged as merged just as Qwen wrote it, so a fix changes "
                "that row; nothing logged. Add --share P: the share (0-100) of the task Qwen "
                "completed, weighed by difficulty")
    if outcome == "escalated":
        print(f"mates: task {a.for_task} was logged escalated. When you finish Qwen's diff "
              "yourself, close it with mates discard N --fixed --share P instead "
              "(accepted-with-fixes)", file=sys.stderr)


def record_fix(a, root):
    """Put the fix into the merged row: accepted-with-fixes, and Qwen's share."""
    if a.share is None:
        return
    row = logrec.amend(cli.LOG, lambda recs: _closing_row(recs, root, a.for_task),
                       {"outcome": "accepted-with-fixes", "qwen_share": a.share,
                        "cause": "fixed by the lead after the merge"})
    print(f"task {row['task_id']} is now accepted-with-fixes, with share {a.share}")
