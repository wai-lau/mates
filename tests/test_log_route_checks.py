"""log-route's four checks from the daily retro: followers off (a start is refused), a repeated
summary, the long-window field, and the routing reason."""
import time

import pytest

import cli  # noqa: F401  (cli first: panes and cli import each other)
import panes
import usage
from cli_harness import Mates, _env, _lead_transcript  # noqa: F401  (_env is an autouse fixture)


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


def _followers(monkeypatch, on):
    monkeypatch.setattr(usage, "read", lambda *a, **k: {
        "on": on, "day": 3, "followers": 2 if on else 0})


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
    _lead_transcript(m, [])  # the window starts at the last row that measured: row one does
    assert m.run("log-route", "claude-self", "one", "r", "--why", "load")[0] == 0
    (panes.session.PROJECTS_DIR / m.key / "lead-sid.jsonl").unlink()
    err = m.run("log-route", "claude-self", "two", "r", "--why", "load")[2]  # no transcript
    assert "got 0 lead tokens" in err and "took the whole window" in err and "when it ends" in err
    monkeypatch.setattr(panes.session, "lead_cost_fields", lambda *a: dict(fields, lead_tokens=0))
    err = m.run("log-route", "claude-self", "three", "r", "--why", "load")[2]
    assert "got 0 lead tokens" in err
    monkeypatch.setattr(panes.session, "lead_cost_fields", lambda *a: dict(fields, lead_tokens=500))
    err = m.run("log-route", "claude-self", "four", "r", "--why", "load")[2]
    assert "under 30 s" in err and "got 0 lead tokens" not in err
    assert [r.get("back_to_back") for r in m.log()] == [None, True, True, None]


def test_a_back_to_back_follower_close_says_so_in_its_row(m, monkeypatch):
    fields = dict.fromkeys(("lead_cache_read", "lead_input", "lead_cache_write", "lead_output"), 0)
    _lead_transcript(m, [])
    monkeypatch.setattr(panes.session, "lead_cost_fields", lambda *a: dict(fields, lead_tokens=0))
    for name in ("one", "two"):
        _close(m, name)
    assert [r.get("back_to_back") for r in m.log()] == [None, True]


def _close(m, summary, *extra):
    """Log a follower close; returns its stderr lines that name --checked."""
    code, _, err = m.run("log-route", "claude-subagent", summary, "r", "--why", "design", *extra)
    assert code == 0
    return [ln for ln in err.splitlines() if "--checked" in ln]


def test_an_accepted_follower_close_without_checked_warns(m):
    (line,) = _close(m, "parser fixed")
    assert "names no check" in line
    assert m.log()[-1]["outcome"] == "accepted" and "checked" not in m.log()[-1]  # still logged


def test_checked_is_recorded_and_silences_the_warning(m):
    assert _close(m, "parser fixed", "--checked", "pytest tests/test_x.py: 12 passed") == []
    assert m.log()[-1]["checked"] == "pytest tests/test_x.py: 12 passed"


def test_a_blank_checked_counts_as_none(m):
    assert len(_close(m, "parser fixed", "--checked", "  ")) == 1
    assert "checked" not in m.log()[-1]


def test_a_close_that_reports_a_claim_warns_once_unless_a_check_is_named(m):
    for summary, extra in (("suite Claimed green", ()),
                           ("it claims a fix", ()),
                           ("claimed half done", ("--outcome", "escalated"))):
        (line,) = _close(m, summary, *extra)
        assert "claim" in line
    assert _close(m, "it claimed a fix, and holds", "--checked", "pytest") == []
    (line,) = _close(m, "unclaimed rows dropped")  # whole words only
    assert "names no check" in line


def test_no_checked_warning_on_other_closes_starts_or_routes(m, monkeypatch):
    assert _close(m, "did not work", "--outcome", "failed") == []
    _followers(monkeypatch, True)
    start = ("--outcome", "started", "--model", "haiku")
    assert _close(m, "fix the claims page, claimed", *start) == []
    err = m.run("log-route", "claude-self", "gave up", "r", "--why", "design",
                "--outcome", "failed")[2]
    assert "--checked" not in err


def _own(m, *extra):
    """Log an accepted row of the lead's own work; returns its stderr lines that name --checked."""
    code, _, err = m.run("log-route", "claude-self", "parser fixed", "r", *extra)
    assert code == 0
    return [ln for ln in err.splitlines() if "--checked" in ln]


def test_an_own_accepted_row_without_a_check_reminds(m):  # the retro for 12-25: 10 of 11 had none
    (line,) = _own(m, "--why", "design")
    assert "names no check" in line and "none:" in line
    assert m.log()[-1]["outcome"] == "accepted" and "checked" not in m.log()[-1]  # still logged


def test_an_own_row_that_names_a_check_or_says_there_is_none_is_quiet(m):
    assert _own(m, "--why", "design", "--checked", "pytest: 12 passed") == []
    assert _own(m, "--why", "design", "--checked", "none: a wording choice") == []
    assert m.log()[-1]["checked"] == "none: a wording choice"


def test_an_own_look_only_row_needs_no_check(m):
    assert _own(m, "--why", "look-only") == []


def test_a_checked_note_that_describes_a_check_to_come_warns(m):
    (line,) = _close(m, "parser fixed", "--checked", "will verify each while fixing")
    assert '"will"' in line or "still to come" in line
    assert _close(m, "parser fixed again", "--checked", "ran the suite: 1035 passed") == []


@pytest.mark.parametrize("note", ["ran suite after the fix", "checked once more",
                                  "read it next to X",
                                  "confirmed it to be green", "verified no pending migrations",
                                  "reran later in the session"])
def test_a_finished_check_is_not_taken_for_one_to_come(m, note):
    assert _close(m, "parser fixed", "--checked", note) == []
