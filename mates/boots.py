"""One log row when the machine (the PC, or WSL alone) has restarted since a repo's last one, so
the daily retro can tell downtime from unlogged work. Runs once per mates start: one read of
/proc/stat and of the log, no process, nothing left running."""
import time
import uuid

import cli
import loadguard
import logrec

SAME_BOOT_S = 120  # the boot time read back moves a little when the clock is corrected


def boot_time():
    """Epoch seconds of the last boot, or None."""
    try:
        for line in (loadguard.PROC / "stat").read_text().splitlines():
            if line.startswith("btime "):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def log_restart(root):
    """Log the last boot for repo `root`, dated at the boot, unless it is logged already or the
    repo has no row from before it. Never raises over the log: a start matters more."""
    boot = boot_time()
    if boot is None:
        return
    try:
        rows = [(logrec.epoch(r.get("ts")), r.get("event")) for r in logrec.records(cli.LOG) or []
                if r.get("repo") == str(root)]
        if not any(t is not None and t < boot - SAME_BOOT_S for t, _ in rows) or any(
                e == "restart" and t is not None and abs(t - boot) <= SAME_BOOT_S for t, e in rows):
            return
        logrec.write(cli.LOG, {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(boot)), "repo": str(root),
            "task_id": uuid.uuid4().hex[:12], "event": "restart", "route": "pane",
            "summary": "the machine restarted", "reason": "found when mates started",
            "outcome": "closed"})
    except OSError:
        return
