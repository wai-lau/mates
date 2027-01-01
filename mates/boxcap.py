"""How many cloud boxes the chats may start, all together (owner rule, 2026-12-31: 8 at a time, 40 a
day). 355 had been started in one day, and Anthropic's docs count on ordinary, individual use.

Only boxes that `mates cloud start` made are counted, from the rule on. One runs until its chat has
seen its end or a commit on hand says it (boxends.py), and for RUNS_S at most. A box that is used
again is no new one of the day; it runs again once its chat has seen it at work."""
import contextlib
import fcntl
import os
import time

import boxends
import cloud

AT_ONCE = 8
A_DAY = 40
SINCE = 1798757340  # 2026-12-31 17:49 at the owner's: what was started before does not count
RUNS_S = 2 * 3600   # a run on a box stops by then
OVER = ("done", "failed", "ended")


def _starting():
    """The folder with one file for each start at work now, named after its process."""
    return cloud._file().with_name("cloud-starting")


def _starts():
    """How many `mates cloud start` are at work and have written no row yet. A file whose process
    is gone is left from a crash."""
    n = 0
    for f in _starting().glob("*"):
        if f.name.isdigit() and int(f.name) != os.getpid():
            if cloud._alive(int(f.name)) and time.time() - f.stat().st_mtime < RUNS_S:
                n += 1
            else:
                f.unlink(missing_ok=True)
    return n


def _midnight(now, days=0):
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday + days, 0, 0, 0, 0, 0, -1))


def count(now):
    """(the starts of the boxes that run, oldest first; how many were started today)."""
    rows = [r for r in cloud.boxes(now=now) if r.get("id") or cloud._alive(r.get("pid"))]
    end, runs = boxends.ends(rows), []
    for r in rows:
        how, when = end.get(r.get("id"), ("unknown", None))
        at = max(r["at"], when) if how == "at work" else r["at"]  # an older box, used again
        if how not in OVER and now - at < RUNS_S and (r["at"] >= SINCE or how == "at work"):
            runs.append(at)
    return sorted(runs), sum(r["at"] >= max(SINCE, _midnight(now)) for r in rows)


def refusal(now):
    """Why no box may start now, and when the next one may; None when one may."""
    runs, today = count(now)
    more = _starts()
    if today + more >= A_DAY:
        day = time.strftime("%m-%d", time.localtime(_midnight(now, 1)))
        return (f"{A_DAY} cloud boxes a day is the most for all chats together, and today's are "
                f"used: the next one may start on {day} at 00:00")
    if len(runs) + more < AT_ONCE:
        return None
    # with n too many, the place is free once n + 1 of them are over
    at = (runs + [now] * more)[len(runs) + more - AT_ONCE] + RUNS_S
    return (f"{AT_ONCE} cloud boxes at once is the most for all chats together, and "
            f"{len(runs) + more} run: the next one may start at "
            f"{time.strftime('%H:%M', time.localtime(at))}, or as soon as one is seen to be over "
            "(its chat reads its end with list_events, or fetches the branch it pushed)")


def line(now):
    """Where the two limits stand, for `mates cloud`."""
    runs, today = count(now)
    more = _starts()
    return (f"All chats together: {len(runs) + more} of at most {AT_ONCE} boxes run now, "
            f"{max(0, A_DAY - today - more)} of today's {A_DAY} are left.")


def day_line(day, now=None):
    """How many boxes count against the limit on `day` (YYYY-MM-DD, local time), for the retro. That
    of 2026-12-31 read 220 starts on one day and no count, and took the limit for broken."""
    at = [r["at"] for r in cloud.boxes(now=now) if r.get("id")
          and time.strftime("%Y-%m-%d", time.localtime(r["at"])) == day]
    if not at:
        return None
    early = sum(t < SINCE for t in at)
    return (f"The limit on {day} (local time, 00:00 to 24:00): {len(at) - early} of {A_DAY} used"
            + (f"; {early} more were started before the limit began, at "
               f"{time.strftime('%H:%M', time.localtime(SINCE))}, and do not count"
               if early else ""))


@contextlib.contextmanager
def place(die):
    """Hold one place for the start inside, or `die` with why there is none. Two starts at the same
    moment cannot take the same place: the look and the note are one step under a lock."""
    folder = _starting()
    folder.mkdir(parents=True, exist_ok=True)
    mine = folder / str(os.getpid())
    with open(folder / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if why := refusal(time.time()):
            die(why, 1)
        mine.touch()
    try:
        yield
    finally:
        mine.unlink(missing_ok=True)
