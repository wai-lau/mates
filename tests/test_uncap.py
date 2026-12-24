"""A project's uncap (the owner lifts the pace and day-1 rules for one repo): every command reads
the same switch for the same repo, and a follower row records what lifted a rule (the retro for
2026-12-23 read an uncapped repo's rows as the switch contradicting itself)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import datetime
import json
import time

import pytest

import cli
import panes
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
    monkeypatch.setattr(usage, "uncap_path", lambda: tmp_path / "uncap.json")
    return tmp_path


def _uncap(day1, root):
    (day1 / "uncap.json").write_text(json.dumps({str(root): "2099-01-01"}))


def test_a_capped_repo_gets_no_follower_on_day_1_on_any_path(m, day1):
    code, out, _ = m.run("followers")
    assert code == 1 and "day 1 of the week has none" in out
    code, _, err = m.run(*START)
    assert code != 0 and "day 1 of the week has none" in err and m.log() == []


def test_an_uncapped_repo_gets_followers_on_every_path_and_says_why(m, day1, monkeypatch):
    _uncap(day1, m.root)
    monkeypatch.setenv("MATES_ROOT", str(m.root))
    monkeypatch.chdir(day1)  # the repo decides, not the folder the command runs in
    code, out, _ = m.run("followers")
    assert code == 0, out
    assert "uncapped for this project until 2099-01-01" in out
    assert "day 1 of the week has none" not in out and "are lifted here" in out
    assert m.run(*START)[0] == 0
    row = m.log()[-1]["followers"]
    assert (row["state"], row["day"], row["uncapped_until"]) == ("on", 1, "2099-01-01")
    assert "snoozed_until" not in row


def test_a_full_window_in_an_uncapped_repo_is_not_blamed_on_day_1(day1):
    h = {"on": False, "day": 1, "followers": 0, "used": 9.0, "allowed": 2.7, "five_hour": 95.0,
         "uncapped_until": "2099-01-01"}
    assert usage.closed_why(h).startswith("window full")


def test_a_follower_row_records_a_snooze(m, day1):
    (day1 / "snooze").write_text(str(time.time() + 3600))
    assert m.run("log-route", "claude-subagent", "one-shot, haiku", "small")[0] == 0
    row = m.log()[-1]["followers"]
    assert row["state"] == "off" and row["snoozed_until"].endswith("Z")
    assert "uncapped_until" not in row


def test_every_reader_of_the_switch_names_the_repo():
    """A bare usage.read() takes the folder the command runs in, so two commands of one lead could
    see two switches."""
    import re
    from pathlib import Path
    bare = [f"{p.name}: {ln.strip()}" for p in sorted(Path(cli.__file__).parent.glob("*.py"))
            for ln in p.read_text().splitlines() if re.search(r"\busage\.read\(\s*\)", ln)]
    assert bare == [] and panes.usage is usage
