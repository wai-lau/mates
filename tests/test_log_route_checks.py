"""log-route's four checks from the daily retro: followers off, a repeated summary, the long-window
field, and the routing reason."""
import time

import pytest

import cli  # noqa: F401  (cli first: panes and cli import each other)
import panes
from cli_harness import Mates, _env  # noqa: F401  (_env is an autouse fixture)


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


def _followers(monkeypatch, on):
    monkeypatch.setattr(panes.usage, "read", lambda *a, **k: {"on": on, "day": 3, "followers": 2 if on else 0})


def test_started_follower_with_followers_off_warns_but_logs(m, monkeypatch):
    _followers(monkeypatch, False)
    code, _, err = m.run("log-route", "claude-subagent", "task, haiku", "r", "--outcome", "started")
    assert code == 0 and "followers are off" in err
    assert m.log()[-1]["followers"]["state"] == "off"


def test_started_follower_with_followers_on_does_not_warn(m, monkeypatch):
    _followers(monkeypatch, True)
    assert "followers are off" not in m.run("log-route", "claude-subagent", "t", "r", "--outcome", "started")[2]


def test_log_ends_with_the_unclosed_follower_rows(m, monkeypatch):
    _followers(monkeypatch, True)
    m.run("log-route", "claude-subagent", "one", "r", "--outcome", "started")
    tid = m.log()[-1]["task_id"]
    out = m.run("log")[1]
    assert out.strip().splitlines()[-1].endswith(tid) and "not closed" in out
    m.run("log-route", "claude-subagent", "back", "r", "--for", tid)
    assert "not closed" not in m.run("log")[1]


def test_a_repeated_summary_warns(m):
    assert "repeats the previous" not in m.run("log-route", "claude-self", "same", "r")[2]
    assert "repeats the previous" in m.run("log-route", "claude-self", "same", "r")[2]
    assert "repeats the previous" not in m.run("log-route", "claude-self", "other", "r")[2]


def test_long_window_is_recorded_on_the_row(m, monkeypatch):
    monkeypatch.setattr(panes.logrec, "last_ts", lambda *a, **k: time.time() - 2 * 3600)
    code, _, err = m.run("log-route", "claude-self", "slow", "r")
    assert code == 0 and "h of the lead's work" in err
    assert m.log()[-1]["long_window"] is True
    monkeypatch.setattr(panes.logrec, "last_ts", lambda *a, **k: time.time() - 100)
    m.run("log-route", "claude-self", "quick", "r")
    assert "long_window" not in m.log()[-1]


def test_why_is_recorded_and_checked(m):
    assert m.run("log-route", "claude-self", "a", "r", "--why", "visual")[0] == 0
    assert m.log()[-1]["why"] == "visual"
    assert m.run("log-route", "claude-self", "b", "r", "--why", "bogus")[0] != 0


def test_a_row_without_why_gets_a_hint_listing_the_choices(m):
    err = m.run("log-route", "claude-self", "c", "r")[2]
    assert "--why" in err and "claude-first" in err and "few-line" in err
    assert "why" not in m.log()[-1]
    assert "--why" not in m.run("log-route", "claude-self", "d", "r", "--why", "load")[2]
