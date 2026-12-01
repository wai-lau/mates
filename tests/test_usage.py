"""How many Claude followers may run at once, from Wai's Claude usage. The pace line is linear
(owner rule, 2026-12-01): 95 % times the share of the 7-day window elapsed. Aggressiveness is how
far usage is under the line (full at one day's share, 95/7 %) times the 5-hour window's room (full
up to 25 %, none past 75 %); followers = round(aggressiveness * 4)."""
import json
import os
import time
from datetime import UTC, datetime

import pytest

import cli
import usage

NOW = 1_800_000_000.0


def _data(used, hours_to_reset, five=10):
    reset = datetime.fromtimestamp(NOW + hours_to_reset * 3600, UTC).isoformat()
    return {"usage": {"seven_day": {"utilization": used, "resets_at": reset},
                      "five_hour": {"utilization": five, "resets_at": reset}}}


@pytest.mark.parametrize("used,hours,day,allowed,followers", [
    (71, 23.7, 7, 95.0, 4),   # the line tops out at 95: 24 under, full
    (80, 30, 6, 91.6, 3),     # 11.6 under: aggressiveness 0.85
    (93, 30, 6, 91.6, 0),     # over the line
    (0, 150, 1, 23.8, 0),     # day 1: none, however far under
    (20, 80, 4, 63.3, 4),     # 43.3 under: full
    (90, 4, 7, 95.0, 1),      # just past the endgame: 5 under, 0.37
    (90, 30, 6, 91.6, 0),     # 1.6 under: 0.12, rounds to none
    (0, 168, 1, 13.6, 0),     # the week's first moment: one day's share up
])
def test_followers_scale_with_the_distance_under_a_linear_pace_line(used, hours, day, allowed, followers):
    h = usage.headroom(_data(used, hours), NOW)
    assert (h["day"], round(h["allowed"], 1), h["followers"], h["on"]) == (day, allowed, followers, followers > 0)


def test_the_line_has_no_steps():
    """An hour later the line is 95/168 % higher, not a whole day's share at midnight; it starts one
    day's share up (owner rule, 2026-12-01), so it never sits below the old whole-day steps."""
    a, b = (usage.headroom(_data(50, hrs), NOW)["allowed"] for hrs in (100, 99))
    assert round(b - a, 4) == round(95 / 168, 4)


@pytest.mark.parametrize("five,followers", [(10, 4), (25, 4), (50, 2), (70, 0), (75, 0), (76, 0)])
def test_the_five_hour_window_scales_followers_down(five, followers):
    """Full room up to 25 %, none at 75 % (Wai, 2026-11-16: "above 75% turn off followers")."""
    assert usage.headroom(_data(20, 80, five=five), NOW)["followers"] == followers


def test_on_and_off_lines():
    on = usage.report(usage.headroom(_data(20, 80, five=50), NOW))
    assert "up to 2 at once" in on and "linear pace line" in on
    off = usage.report(usage.headroom(_data(20, 80, five=76), NOW))
    assert "Claude followers off" in off and "keep working" in off


def _write(tmp_path, data, age_s=0):
    p = tmp_path / "statusline_usage.json"
    p.write_text(json.dumps(data) if not isinstance(data, str) else data)
    os.utime(p, (time.time() - age_s, time.time() - age_s))
    return p


def test_stale_missing_or_broken_usage_means_off(tmp_path):
    assert usage.read(tmp_path / "missing.json")["on"] is False
    assert usage.read(_write(tmp_path, _data(0, 150), age_s=601))["on"] is False
    assert usage.read(_write(tmp_path, "{not json"))["on"] is False
    assert usage.read(_write(tmp_path, {"usage": {}}))["on"] is False


def test_followers_command(tmp_path, monkeypatch, capsys):
    reset = datetime.fromtimestamp(time.time() + 23 * 3600, UTC).isoformat()
    p = _write(tmp_path, {"usage": {"seven_day": {"utilization": 50, "resets_at": reset},
                                    "five_hour": {"utilization": 20, "resets_at": reset}}})
    monkeypatch.setattr(usage, "cache_path", lambda: p)
    assert cli.main(["followers"]) == 0  # an open command: Wai can run it too
    out = capsys.readouterr().out
    assert out.startswith(usage.QWEN + "Claude followers on:") and "50%" in out and "13.6%" in out
    p.write_text(json.dumps({"usage": {"seven_day": {"utilization": 96, "resets_at": reset},
                                       "five_hour": {"utilization": 20, "resets_at": reset}}}))
    assert cli.main(["followers"]) == 1
    assert capsys.readouterr().out.startswith(usage.QWEN + "Claude followers off")


# --- the last 3 hours before the weekly reset (Wai, 2026-11-17: "when there are 3 hours before
# weekly usage refreshes, try to set a pace to reach 99% usage when the usage refreshes, don't
# arbitrarily burn, but significantly downweight model costs during this time"). A pace line rises
# from the cap's 95% at 3 h out to 99% at the reset; followers are on while usage is under it
# (and the 5-hour window allows), and the report says Claude's cost counts low.

@pytest.mark.parametrize("used,hours,on,line", [
    (88, 2.5, True, 95.67),   # 2.5 h left: the line is 95 + 4 * (0.5 / 3)
    (95.5, 1.5, True, 97.0),  # past the old 95% reserve, still under the line
    (97.5, 1.5, False, 97.0), # ahead of the pace: off until the line catches up
    (98.5, 0.1, True, 98.87),     # 6 min left: the line is nearly 99
    (88, 3.5, True, None),    # 3.5 h left: the linear line is 93.0, 5.0 under it
])
def test_endgame_pace_line(used, hours, on, line):
    h = usage.headroom(_data(used, hours), NOW)
    assert h["on"] is on
    if line is None:
        assert not h["endgame"]
    else:
        assert h["endgame"] and round(h["line"], 2) == line
        assert ("counts low" in usage.report(h)) is on


def test_endgame_still_minds_the_five_hour_window():
    assert usage.headroom(_data(88, 2, five=80), NOW)["on"] is False


def test_off_lines_say_keep_working():
    """Leads read a bare "off" as "wait for the reset" (2026-11-17): every off line says the
    only change is no new subagents, and an endgame off line drops "counts low"."""
    off = usage.report(usage.headroom(_data(93, 30), NOW))
    assert off.startswith(usage.QWEN + "Claude followers off") and "keep working" in off
    end_off = usage.report(usage.headroom(_data(97.5, 1.5), NOW))
    assert end_off.startswith(usage.QWEN + "Claude followers off") and "keep working" in end_off and "counts low" not in end_off
    stale = usage.report({"on": False, "why": "the usage cache is over 10 minutes old"})
    assert "keep working" in stale


@pytest.mark.parametrize("hours,endgame", [(3.0, True), (3.01, False), (0.0, False), (-0.5, False)])
def test_endgame_window_edges(hours, endgame):
    """Exactly 3 h out is in the endgame; at or past the reset (a stale cache) it is not."""
    assert usage.headroom(_data(50, hours), NOW)["endgame"] is endgame


def test_a_snoozed_pace_cap_means_work_through_it_but_followers_still_follow_the_switch(tmp_path, monkeypatch):
    """Wai, 2026-11-18: "for pace-snooze, if I've toggled it on, it means work through paced
    limits / no Claude followers still applies though"."""
    snooze = tmp_path / "pace-snooze"
    snooze.write_text(str(int(NOW + 1800)))
    monkeypatch.setattr(usage, "snooze_path", lambda: snooze)
    h = usage.headroom(_data(93, 30), NOW)  # day 6: over pace, followers off
    assert h["on"] is False and h["snoozed_until"] == NOW + 1800
    line = usage.report(h)
    assert line.startswith(usage.QWEN + "pace cap snoozed") and "never wait for the allowance" in line and "followers off" in line
    snooze.write_text(str(int(NOW - 60)))  # an expired snooze says nothing
    assert "snoozed" not in usage.report(usage.headroom(_data(93, 30), NOW))
