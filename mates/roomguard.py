"""The load guard as send, answer and add run it: refuse, go ahead (--despite-load, or a repo
that runs Qwen whenever it needs, both logged) or wait for lasting room (--wait-room)."""
import sys
import uuid

import cli
import logrec
import pie


def log_despite_load(root, reason, command, always=False):
    """Log, as a pane event (route "pane"), that Qwen started past the load guard: the lead forced
    it, or (`always`) the repo runs Qwen whenever it needs and mates went ahead by itself. The row
    says which: the retro for 12-25 read five of the second kind as a lead's overrides."""
    logrec.write(cli.LOG, {"repo": str(root), "task_id": uuid.uuid4().hex[:12],
                           "summary": f"despite-load {command}" + (
                               " (this repo may run Qwen at any time)" if always else ""),
                           "event": "despite-load",
                           "route": "pane", "reason": reason, "outcome": "closed"})


def load_guard(root, despite, command, wait=False, stamp=None):
    """Refuse to start Qwen generating while the machine lacks room for it (owner rule, 2026-12-13:
    the bar is on the resources Qwen uses; see loadguard). `--despite-load` goes ahead, says so
    and logs it; `--wait-room` waits for lasting room first (cli.loadguard.wait_room), running
    `stamp` on each look so the reaper does not close the pane meanwhile. A repo that runs Qwen
    whenever it needs waits only in the hold-off after a low-memory unload, then goes ahead."""
    if command != "answer" and (why := pie.refusal(root)):  # an open task gets its answer
        cli.die(f"Qwen gets no new work now: {why}. What Wai asks for goes on as always", 1)
    limit = cli.loadguard.WAIT_ROOM_MAX_S // 60
    always = cli.loadguard.qwen_always(root)
    # owner decision, 2026-12-22: a repo that runs Qwen whenever it needs also waits out the
    # hold-off after a low-memory unload, so its next message does not reload Qwen into the shortage
    if always and (ago := cli.loadguard.recent_unload()) is not None:
        print(f"mates: mates unloaded Qwen {ago} min ago for lack of memory; waiting for lasting "
              f"room for Qwen (up to {limit} minutes), as every repo does now", file=sys.stderr)
        if (left := cli.loadguard.wait_room(tick=stamp)) is not None:
            print(f"mates: {left}; going ahead after {limit} minutes (this repo runs Qwen "
                  "whenever it needs)", file=sys.stderr)
            log_despite_load(root, left, command, always=True)
        return
    if wait and not always:
        print(f"mates: waiting for lasting room for Qwen (up to {limit} minutes)", file=sys.stderr)
        if (left := cli.loadguard.wait_room(tick=stamp)) is not None:
            cli.die(f"{left}: no lasting room for Qwen in {limit} minutes; route this task to a "
                    "Claude follower or do it yourself")
        return
    reason = cli.loadguard.load_refusal()
    if reason is None:
        return
    if (ago := cli.loadguard.recent_unload()) is not None:
        reason += (f" (mates unloaded Qwen {ago} min ago for this; mates {command} --wait-room, "
                   "run in the background as it waits up to "
                   f"{limit} minutes, sends once Windows has had room for 3 minutes)")
    if cli.loadguard.qwen_always(root):  # this repo runs Qwen whenever it needs (owner, 2026-12-13)
        print(f"mates: {reason}; going ahead (this repo runs Qwen whenever it needs)",
              file=sys.stderr)
        log_despite_load(root, reason, command, always=True)
        return
    if despite:
        print(f"mates: {reason}; going ahead (--despite-load)", file=sys.stderr)
        log_despite_load(root, reason, command)
        return
    cli.die(f"{reason}: Qwen is skipped while the machine lacks room for it. Route this task to a "
            f"Claude follower or do it yourself (mates {command} --despite-load overrides)")
