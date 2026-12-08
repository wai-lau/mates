"""Claude usage left under Wai's pace cap, for Claude followers.

owner rule, 2026-11-16: use stronger agents for complex problems or for more throughput; enable Claude
followers if there is more than one day's worth of usage left under the pace-snooze. The pace cap
(~/.claude/hooks/pace-cap.py, snoozed
with `pace-snooze`) starts one day's share up and rises evenly; the followers' line is the even
one, without that day (owner rule, 2026-12-01): 95 % times the share of the 7-day window elapsed. How many Claude followers
may run at once (0 to MAX_FOLLOWERS) scales with how far usage is under that line (full at one
day's share, 95/7 %, under it) times the room in the rolling 5-hour window (full up to
FIVE_HOUR_EASY used, none past FIVE_HOUR_MAX (owner rule, 2026-12-08: off only from 90 %; was 75 %), as a burst of
followers fills that window, and then every session stalls). Usage comes from the statusline's cache,
as for the cap; missing, stale or unreadable usage means off (never spend blind).
"""
import json
import math
import os
import time
from datetime import datetime
from pathlib import Path

RESERVE = 95.0  # the followers' even line reaches this at the reset
WEEK = 7 * 86400
DAY_SHARE = RESERVE / 7
FIVE_HOUR_MAX = 90.0
FIVE_HOUR_EASY = 25.0  # the 5-hour window allows full aggressiveness up to here, then less, linearly
MAX_FOLLOWERS = 4  # Claude followers at once at full aggressiveness
# The last ENDGAME_S before the weekly reset (owner rule, 2026-11-17: when there are 3 hours before weekly
# usage refreshes, set a pace to reach 99% usage at the refresh; do not burn arbitrarily, but significantly
# downweight model costs during this time): a pace line
# rises from RESERVE at the window's start to ENDGAME_TARGET at the reset, and followers are on
# while usage is under it. (The owner's own prompt cap, ~/.claude/hooks/pace-cap.py, has its own line,
# which rises to 100 % at the reset since 2026-12-01.)
ENDGAME_S = 3 * 3600
TOP = 99.5  # followers stop here even in the endgame: the rest is the auto-fixer's (owner rule, 2026-12-01)
ENDGAME_TARGET = 99.0
STALE_S = 600  # the statusline refreshes the cache every 60 s; the cap ignores it past 10 min


def snooze_path():
    return Path.home() / ".claude" / "cache" / "pace-snooze"


def _snoozed_until(now):
    """When Wai's pace-snooze ends (epoch s), or None when it is not on. A snooze means work
    through the paced limits (owner rule, 2026-11-18: for pace-snooze, if toggled on, work through paced
    limits; the no-Claude-followers rule still applies)."""
    try:
        until = float(snooze_path().read_text().strip())
    except (OSError, ValueError):
        return None
    return until if until > now else None


def cache_path():
    return Path.home() / ".claude" / "cache" / "statusline_usage.json"


def headroom(data, now):
    """{"on", "followers", "aggr", "used", "day", "allowed", "left", "five_hour", ...} from the
    statusline's usage data. allowed is the linear pace line, left how far usage is under it."""
    sd = data["usage"]["seven_day"]
    five = float(data["usage"]["five_hour"]["utilization"])
    used = float(sd["utilization"])
    reset = datetime.fromisoformat(sd["resets_at"]).timestamp()
    elapsed = min(WEEK, max(0.0, now - (reset - WEEK)))
    day = max(1, math.ceil(elapsed / 86400))
    allowed = RESERVE * elapsed / WEEK
    left = allowed - used
    to_reset = reset - now
    h = {"used": used, "day": day, "allowed": allowed, "left": left, "five_hour": five,
         "endgame": 0 < to_reset <= ENDGAME_S, "to_reset": to_reset, "snoozed_until": _snoozed_until(now)}
    if h["endgame"]:
        h["line"] = endgame_line(to_reset)
        pace = 1.0 if used < TOP else 0.0  # the last 3 h: spend what is left at will (owner rule, 2026-12-01)
    else:
        pace = min(1.0, max(0.0, left / DAY_SHARE))
        if day == 1:
            pace = 0.0  # no Claude followers on day 1 of the week (owner rule, 2026-11-20)
    room = min(1.0, max(0.0, (FIVE_HOUR_MAX - five) / (FIVE_HOUR_MAX - FIVE_HOUR_EASY)))
    h["aggr"] = pace * room
    h["followers"] = math.floor(h["aggr"] * MAX_FOLLOWERS + 0.5)  # under 1/8 aggressiveness: none
    h["on"] = h["followers"] > 0
    # Claude first (owner rule, 2026-12-07): with more than a day of usage under the pace line, or in
    # the endgame, work goes to Claude subagents and none to Qwen; Qwen covers only while followers are off.
    h["claude_first"] = h["on"] and (h["endgame"] or left > DAY_SHARE)
    return h


def endgame_line(to_reset):
    """The pace line `to_reset` seconds before the weekly reset, in the last ENDGAME_S."""
    return RESERVE + (ENDGAME_TARGET - RESERVE) * (1 - to_reset / ENDGAME_S)


def read(path=None, now=None):
    """headroom() of the cache, or {"on": False, "why": ...} when it cannot be trusted."""
    path = Path(path or cache_path())
    now = time.time() if now is None else now
    try:
        if now - os.stat(path).st_mtime > STALE_S:
            return {"on": False, "why": f"the usage cache is over {STALE_S // 60} minutes old"}
        return headroom(json.loads(path.read_text()), now)
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"on": False, "why": f"no usable usage data ({type(e).__name__})"}


KEEP_WORKING = ("No new Claude subagents; keep working now: Qwen is your follower, so hand it what you would "
                "hand a Claude follower when a red check proves it done, and do the rest yourself")
# Qwen is never paced (owner rule, 2026-11-20: Qwen is always allowed as a follower and needs no pace):
# a bare "followers off" read as Qwen off too, and both leads sent Qwen nothing for a day.
QWEN = "Qwen followers: always on, no pace, except while Claude comes first. "


def report(h):
    """One line for the lead (plus a note when Wai has snoozed the pace cap)."""
    line = _report(h)
    if h.get("claude_first") and not h.get("endgame"):
        line += (". Claude first: more than a day of usage is under the pace line, so give every task to "
                 "Claude subagents, none to Qwen (mates send refuses)")
    if h.get("snoozed_until"):
        # First, so the allowance figures after it never read as "wait" (owner rule, 2026-11-18, after a lead
        # scheduled a later pickup while snoozed: pace-snooze on means keep working, just do not
        # launch Claude followers).
        line = (f"pace cap snoozed until {time.strftime('%H:%M', time.localtime(h['snoozed_until']))}: keep "
                "working now through the paced limits, with Qwen and yourself; never wait for the allowance. "
                "Claude followers still follow this switch: " + line)
    return QWEN + line


def _opened(h):
    """How many followers are open and where, when the caller counted them
    (panes.follower_slots)."""
    if "open" not in h:
        return ""
    n = sum(h["open"].values())
    return f"{n} open: " + ", ".join(f"{k} {v}" for k, v in h["open"].items()) if n else "none open"


def _slots(h):
    """How many Claude followers may start: the switch's own number, or with the open ones taken
    off (`max`, set by panes.follower_slots) what is left of it."""
    if "max" not in h:
        return f"up to {h['followers']} at once"
    full = "" if h["followers"] else "; no new one until one of them closes"
    return f"{h['followers']} more may start now (up to {h['max']} at once; {_opened(h)}{full})"


def _report(h):
    opened = f" ({_opened(h)})" if _opened(h) else ""
    if "why" in h:
        return f"Claude followers off{opened}: {h['why']}. {KEEP_WORKING}"
    state = "on" if h["on"] else "off"
    if not h["on"]:
        state += opened
    if h.get("endgame"):
        five = "under" if h["five_hour"] <= FIVE_HOUR_MAX else "over"
        return (f"Claude followers {state}" + (f": {_slots(h)}" if h["on"] else "")
                + f". Endgame, {h['to_reset'] / 3600:.1f} h to the weekly reset, 7-day usage {h['used']:.0f}%: "
                f"spend what is left at will on real work, up to {TOP}% (no pace line until the reset); 5-hour usage "
                f"{h['five_hour']:.0f}%, {five} the {FIVE_HOUR_MAX:.0f}% limit. "
                + ("Turbo mode until the reset: Claude's cost counts low, so move all work off Qwen to "
                   "Claude subagents (mates send refuses; hand open Qwen tasks over); real work only, no "
                   "make-work" if h["on"] else KEEP_WORKING))
    where = (f"{h['left']:.1f}% under it ({h['left'] / DAY_SHARE * 24:.0f} h of pace)" if h["left"] > 0
             else f"{-h['left']:.1f}% over it")
    head = (f"Claude followers on: {_slots(h)} (aggressiveness {h['aggr'] * 100:.0f}%)"
            if h["on"] else f"Claude followers {state}")
    day1 = ", and day 1 of the week has none" if h["day"] == 1 else ""
    return (f"{head}. 7-day usage {h['used']:.0f}%, the linear pace line {h['allowed']:.1f}% (day {h['day']} of 7): "
            f"{where}; full aggressiveness at {DAY_SHARE:.1f}% under{day1}. 5-hour usage {h['five_hour']:.0f}%: "
            f"full up to {FIVE_HOUR_EASY:.0f}%, less to none at {FIVE_HOUR_MAX:.0f}%"
            + ("" if h["on"] else f". {KEEP_WORKING}"))
