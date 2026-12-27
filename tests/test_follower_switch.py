"""The switch that `mates followers` prints: the same answer on every path that starts a follower,
and a follower row records it, with the pace snooze when one is on."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import datetime
import json
import time

import pytest

import usage
from cli_harness import _env, m  # noqa: F401  (fixtures)

START = ("log-route", "claude-subagent", "survey, haiku", "wide read", "--why", "load",
         "--outcome", "started", "--model", "haiku")


@pytest.fixture
def day1(m, monkeypatch, tmp_path):
    """Day 1 of the week, usage just over the pace line, the 5-hour window empty."""
    reset = datetime.datetime.fromtimestamp(time.time() + 6.8 * 86400, datetime.UTC)
    data = {"usage": {"seven_day": {"utilization": 9.0, "resets_at": reset.isoformat()},
                      "five_hour": {"utilization": 5.0}}}
    cache = tmp_path / "usage.json"
    cache.write_text(json.dumps(data))
    monkeypatch.setattr(usage, "cache_path", lambda: cache)
    monkeypatch.setattr(usage, "snooze_path", lambda: tmp_path / "snooze")
    return tmp_path


def test_no_follower_on_day_1_on_any_path(m, day1):
    code, out, _ = m.run("followers")
    assert code == 1 and "day 1 of the week has none" in out
    code, _, err = m.run(*START)
    assert code != 0 and "day 1 of the week has none" in err and m.log() == []


def test_a_follower_row_records_a_snooze(m, day1):
    (day1 / "snooze").write_text(str(time.time() + 3600))
    assert m.run("log-route", "claude-subagent", "one-shot, haiku", "small")[0] == 0
    row = m.log()[-1]["followers"]
    assert row["state"] == "off" and row["snoozed_until"].endswith("Z")
