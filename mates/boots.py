"""One log row for each restart of the machine (the PC, or WSL alone), so the daily retro can tell
downtime from unlogged work. Runs once per mates start: one read of
/proc/stat and of the log, no process, nothing left running."""
import time
import uuid

import cli
import loadguard
import logrec

SAME_BOOT_S = 120  # for rows from before they had `boot`


def boot_time():
    """Epoch seconds of the last boot, or None."""
    try:
        for line in (loadguard.PROC / "stat").read_text().splitlines():
            if line.startswith("btime "):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def boot_id():
    """The kernel's own name for this boot, or None. The boot time read back is no name: it is the
    clock minus the uptime, and moved by 30 minutes within one boot of 2026-12-31, which left
    four rows."""
    try:
        return (loadguard.PROC / "sys/kernel/random/boot_id").read_text().strip() or None
    except OSError:
        return None


def log_restart(root):
    """Log the last boot, dated at the boot, once for the whole machine: the first mates to start
    after it adds the row, the next ones add their repo to its `repos` (one boot used to leave a
    row per repo: 8 on 2026-12-24). Nothing for a repo with no row from before the boot. Never
    raises over the log: a start matters more."""
    boot, name, me = boot_time(), boot_id(), str(root)
    if boot is None:
        return

    def this_boot(recs):
        return [r for r in recs if r.get("event") == "restart"
                and (r["boot"] == name if name and r.get("boot") else
                     abs((logrec.epoch(r.get("ts")) or 0) - boot) <= SAME_BOOT_S)]

    def names(r):
        return r.get("repos") or [r.get("repo")]

    try:
        rows = logrec.records(cli.LOG) or []
        if any(me in names(r) for r in this_boot(rows)) or not any(
                r.get("repo") == me and (logrec.epoch(r.get("ts")) or boot) < boot - SAME_BOOT_S
                for r in rows):
            return
        logrec.amend(cli.LOG, lambda recs: next(iter(this_boot(recs)), None),
                     lambda r: {"repos": sorted({*names(r), me})}, new={
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(boot)), "repo": me,
            "repos": [me], "task_id": uuid.uuid4().hex[:12], "event": "restart", "route": "pane",
            "summary": "the machine restarted", "reason": "found when mates started",
            "outcome": "closed", **({"boot": name} if name else {})})
    except OSError:
        return
