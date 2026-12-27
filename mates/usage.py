"""Claude usage left under Wai's pace cap, for Claude followers.

owner rule, 2026-11-16: use stronger agents for complex problems or for more throughput; enable Claude
followers if there is more than one day's worth of usage left under the pace-snooze. The pace cap
(~/.claude/hooks/pace-cap.py, snoozed
with `pace-snooze`) starts one day's share up and rises evenly; the followers' line is the even
one, without that day (owner rule, 2026-12-01): 95 % times the share of the 7-day window elapsed. How many Claude followers
may run at once (0 to MAX_FOLLOWERS, no limit at full room) scales with how far usage is
under that line (full at one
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
MAX_FOLLOWERS = 4  # Claude followers at once per unit of aggressiveness, while room is partial
# At full room (a day's share or more under the pace line, the 5-hour window at FIVE_HOUR_EASY or
# less, or the endgame) there is no cap (owner rule, 2026-12-22: followers uncapped at full
# room): the count is this stand-in for "any number".
NO_LIMIT = 99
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
    h["followers"] = NO_LIMIT if h["aggr"] >= 1.0 else \
        math.floor(h["aggr"] * MAX_FOLLOWERS + 0.5)  # under 1/8 aggressiveness: none
    h["on"] = h["followers"] > 0
    # Claude first (owner rule, 2026-12-07): with more than a day of usage under the pace line, or in
    # the endgame, work goes to Claude subagents and none to Qwen; Qwen covers only while followers are off.
    h["claude_first"] = h["on"] and (h["endgame"] or left > DAY_SHARE)
    return h


def endgame_line(to_reset):
    """The pace line `to_reset` seconds before the weekly reset, in the last ENDGAME_S."""
    return RESERVE + (ENDGAME_TARGET - RESERVE) * (1 - to_reset / ENDGAME_S)


def uncap_path():
    return Path.home() / ".claude" / "cache" / "followers-uncap.json"


def _uncapped(now, cwd=None):
    """The date a project's uncap runs until, when the working directory is inside one that is
    on. followers-uncap.json maps a repo path to an ISO date (owner rule, 2026-12-23: agents
    uncapped for the Spire project until 2027): the weekly pace and the day-1 rule are lifted
    there, the 5-hour window is not."""
    try:
        table = json.loads(uncap_path().read_text())
    except (OSError, ValueError):
        return None
    here = os.path.realpath(cwd or os.getcwd())
    for repo, until in table.items():
        root = os.path.realpath(os.path.expanduser(repo))
        inside = here == root or here.startswith(root + os.sep)
        if inside and datetime.fromisoformat(until).timestamp() > now:
            return until
    return None


def _uncap(h, until):
    five = h["five_hour"]
    room = min(1.0, max(0.0, (FIVE_HOUR_MAX - five) / (FIVE_HOUR_MAX - FIVE_HOUR_EASY)))
    h["aggr"] = room
    h["followers"] = NO_LIMIT if room >= 1.0 else math.floor(room * MAX_FOLLOWERS + 0.5)
    h["on"] = h["followers"] > 0
    h["uncapped_until"] = until
    return h


def read(path=None, now=None, cwd=None, uncap=True):
    """headroom() of the cache, or {"on": False, "why": ...} when it cannot be trusted. Without
    `uncap` it is the pace line itself, also for a project it is lifted for."""
    path = Path(path or cache_path())
    now = time.time() if now is None else now
    try:
        if now - os.stat(path).st_mtime > STALE_S:
            return {"on": False, "why": f"the usage cache is over {STALE_S // 60} minutes old"}
        h = headroom(json.loads(path.read_text()), now)
        until = _uncapped(now, cwd) if uncap else None
        return _uncap(h, until) if until and not h.get("endgame") else h
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"on": False, "why": f"no usable usage data ({type(e).__name__})"}


KEEP_WORKING = ("No new Claude subagents; keep working now: Qwen is your follower, so hand it what you would "
                "hand a Claude follower when a red check proves it done, and do the rest yourself")
# Qwen is never paced (owner rule, 2026-11-20: Qwen is always allowed as a follower and needs no pace):
# a bare "followers off" read as Qwen off too, and both leads sent Qwen nothing for a day.
QWEN = "Qwen followers: always on, no pace, except while Claude comes first. "


def report(h):
    """One line for the lead (plus a note when Wai has snoozed the pace cap)."""
    if h.get("stop"):
        return (f"No Claude follower and no Qwen task: this chat chose its work itself "
                f"({h['own']}), and that may not go on now: {h['stop']}. Finish the step you are "
                "in, commit it and run `mates own --done`. What Wai asks for goes on as always")
    line = _report(h)
    if h.get("claude_first") and not h.get("endgame"):
        line += (". Claude first: more than a day of usage is under the pace line, so give every task to "
                 "Claude subagents, none to Qwen (mates send refuses)")
    if h.get("uncapped_until"):
        line = (f"Claude agents uncapped for this project until {h['uncapped_until']} "
                "(the 5-hour window still applies): " + line)
    if h.get("snoozed_until"):
        # First, so the allowance figures after it never read as "wait" (owner rule, 2026-11-18, after a lead
        # scheduled a later pickup while snoozed: pace-snooze on means keep working, just do not
        # launch Claude followers).
        line = (f"pace cap snoozed until {time.strftime('%H:%M', time.localtime(h['snoozed_until']))}: keep "
                "working now through the paced limits, with Qwen and yourself; never wait for the allowance. "
                "Claude followers still follow this switch: " + line)
    return QWEN + line


def _opened(h):
    """How many followers are open and where, with their start rows' ids, when the caller
    counted them (panes.follower_slots: `open` is {repo name: [row id, ...]})."""
    if "open" not in h:
        return ""
    n = sum(len(ids) for ids in h["open"].values())
    if not n:
        return "none open"
    return f"{n} open: " + ", ".join(f"{k} {len(ids)} ({', '.join(ids)})"
                                     for k, ids in h["open"].items())


def _slots(h):
    """How many Claude followers may start: the switch's own number, or with the open ones taken
    off (`max`, set by panes.follower_slots) what is left of it."""
    if "max" not in h:
        if h["followers"] >= NO_LIMIT:
            return "no limit (full room)"
        return f"up to {h['followers']} at once"
    if h["max"] >= NO_LIMIT:
        return f"any number may start now (no limit at full room; {_opened(h)})"
    return f"{h['followers']} more may start now (up to {h['max']} at once; {_opened(h)}{_kept(h)})"


def _kept(h):
    """Which projects a slot is kept for: on what the owner asked for, or before this one on the
    ladder or in the pie (pie.kept_for)."""
    return f"; kept for {', '.join(h['kept'])}, which Wai puts first" if h.get("kept") else ""


def whose(h):
    """Which kind of work the number is for (ownwork.py)."""
    if "own" not in h or h.get("stop"):
        return ""
    if h["own"]:
        return f" This is for work this chat chose itself: {h['own']}."
    return (' This is for what Wai asked for; before work that nobody asked for, run '
            '`mates own "<what>"`.')


def closed_why(h):
    """Why no Claude follower may start now, or None when one may. `h` is read(), or
    panes.follower_slots with the open followers taken off: on with none left means every
    slot is taken."""
    if "why" in h:
        return h["why"]
    if h.get("followers"):
        return None
    if h.get("stop") or h.get("over_share"):
        return h.get("stop") or h["over_share"]
    if h.get("on"):
        return f"every slot taken: {_opened(h)}{_kept(h)}"
    if h.get("day") == 1 and not h.get("endgame") and not h.get("uncapped_until"):
        return "day 1 of the week has none"
    if "used" not in h:
        return "window full"
    if h.get("endgame"):
        return (f"window full: 7-day usage {h['used']:.1f}% (followers stop at {TOP}%), "
                f"5-hour usage {h['five_hour']:.0f}%")
    return (f"window full: 7-day usage {h['used']:.0f}% against the pace line "
            f"{h['allowed']:.1f}%, 5-hour usage {h['five_hour']:.0f}%")


def _state(h, on):
    """The word after "Claude followers": on, or off with the reason when no slot is free."""
    opened = f" ({_opened(h)})" if _opened(h) else ""
    if on:
        return "on"
    if h["on"]:  # the switch allows some, but open starts take every slot
        return f"off ({closed_why(h)})"
    if h.get("endgame"):  # "off (window full)" first: an "endgame" lead line read as leave to start
        some = any(h.get("open", {}).values())
        return "off (window full" + (f"; {_opened(h)})" if some else ")")
    return "off" + opened


def _report(h):
    if "why" in h:
        opened = f" ({_opened(h)})" if _opened(h) else ""
        return f"Claude followers off{opened}: {h['why']}. {KEEP_WORKING}"
    on = h["on"] and h["followers"] > 0
    state = _state(h, on)
    if h.get("endgame"):
        five = "under" if h["five_hour"] <= FIVE_HOUR_MAX else "over"
        tail = (f"5-hour usage {h['five_hour']:.0f}%, {five} the {FIVE_HOUR_MAX:.0f}% limit. ")
        if not on:
            return (f"Claude followers {state}. Endgame, {h['to_reset'] / 3600:.1f} h to the "
                    f"weekly reset, 7-day usage {h['used']:.0f}% (followers stop at {TOP}%); "
                    + tail + KEEP_WORKING)
        return (f"Claude followers on: {_slots(h)}"
                + f". Endgame, {h['to_reset'] / 3600:.1f} h to the weekly reset, 7-day usage "
                f"{h['used']:.0f}%: spend what is left at will on real work, up to {TOP}% (no pace "
                "line until the reset); " + tail
                + "Turbo mode until the reset: Claude's cost counts low, so move all work off Qwen "
                "to Claude subagents (mates send refuses; hand open Qwen tasks over); real work "
                "only, no make-work")
    where = (f"{h['left']:.1f}% under it ({h['left'] / DAY_SHARE * 24:.0f} h of pace)" if h["left"] > 0
             else f"{-h['left']:.1f}% over it")
    head = (f"Claude followers on: {_slots(h)} (aggressiveness {h['aggr'] * 100:.0f}%)"
            if on else f"Claude followers {state}")
    lifted = h.get("uncapped_until")  # then neither the pace line nor day 1 holds followers back
    day1 = ", and day 1 of the week has none" if h["day"] == 1 and not lifted else ""
    rule = "; the pace and day-1 rules are lifted here" if lifted else \
        f"; full aggressiveness at {DAY_SHARE:.1f}% under{day1}"
    return (f"{head}. 7-day usage {h['used']:.0f}%, the linear pace line {h['allowed']:.1f}% (day {h['day']} of 7): "
            f"{where}{rule}. 5-hour usage {h['five_hour']:.0f}%: "
            f"full up to {FIVE_HOUR_EASY:.0f}%, less to none at {FIVE_HOUR_MAX:.0f}%"
            + ("" if on else f". {KEEP_WORKING}"))
