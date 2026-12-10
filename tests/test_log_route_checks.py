"""log-route's four checks from the daily retro: followers off (a start is refused), a repeated
summary, the long-window field, and the routing reason."""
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


def test_started_follower_with_followers_off_is_refused(m, monkeypatch):
    _followers(monkeypatch, False)
    code, _, err = m.run("log-route", "claude-subagent", "task, haiku", "r", "--outcome", "started",
                         "--model", "haiku")
    assert code != 0 and "no Claude follower may start now" in err and "Qwen" in err
    assert m.log() == []


def test_started_follower_with_followers_on_logs_quietly(m, monkeypatch):
    _followers(monkeypatch, True)
    code, _, err = m.run("log-route", "claude-subagent", "t", "r", "--outcome", "started",
                         "--model", "haiku")
    assert code == 0 and "may start" not in err and m.log()[-1]["outcome"] == "started"


def test_log_ends_with_the_unclosed_follower_rows(m, monkeypatch):
    _followers(monkeypatch, True)
    m.run("log-route", "claude-subagent", "one", "r", "--outcome", "started", "--model", "haiku")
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


def test_a_back_to_back_row_with_no_lead_tokens_says_why(m, monkeypatch):
    """A row under 30 s after the previous one with 0 lead tokens (or none measured) says the
    previous row took the whole window; one with tokens of its own keeps the plain warning."""
    fields = dict.fromkeys(("lead_cache_read", "lead_input", "lead_cache_write", "lead_output"), 0)
    assert m.run("log-route", "claude-self", "one", "r", "--why", "load")[0] == 0
    err = m.run("log-route", "claude-self", "two", "r", "--why", "load")[2]  # no transcript
    assert "got 0 lead tokens" in err and "took the whole window" in err and "when it ends" in err
    monkeypatch.setattr(panes.session, "lead_cost_fields", lambda *a: dict(fields, lead_tokens=0))
    err = m.run("log-route", "claude-self", "three", "r", "--why", "load")[2]
    assert "got 0 lead tokens" in err
    monkeypatch.setattr(panes.session, "lead_cost_fields", lambda *a: dict(fields, lead_tokens=500))
    err = m.run("log-route", "claude-self", "four", "r", "--why", "load")[2]
    assert "under 30 s" in err and "got 0 lead tokens" not in err
