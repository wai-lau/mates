"""`--why claude-first` on a row while Claude does not come first (the retro for 2026-12-23: three
follower starts gave it with the switch saying otherwise): a warning, and the row is logged."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import pytest

import usage
from cli_harness import _env, m  # noqa: F401  (fixtures)

OFF = {"on": True, "day": 3, "followers": 4, "left": 2.0, "claude_first": False}
FIRST = {**OFF, "left": 20.0, "claude_first": True}
TURBO = {**OFF, "endgame": True, "to_reset": 3600}
WARNS = "Claude does not come first"


def _log(m, monkeypatch, h, *extra, route="claude-subagent", why="claude-first"):
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(h))
    code, _, err = m.run("log-route", route, "survey, haiku", "wide read", "--why", why, *extra)
    assert code == 0, err
    return err


START = ("--outcome", "started", "--model", "haiku")


def test_it_warns_when_claude_does_not_come_first(m, monkeypatch):
    assert WARNS in _log(m, monkeypatch, OFF, *START)
    assert m.log()[-1]["why"] == "claude-first"  # logged as given


def test_the_leads_own_work_is_held_to_it_too(m, monkeypatch):
    assert WARNS in _log(m, monkeypatch, OFF, route="claude-self")


@pytest.mark.parametrize("h", [FIRST, TURBO, {"on": False, "why": "no usable usage data"}])
def test_no_warning_when_it_holds_or_cannot_be_known(m, monkeypatch, h):
    assert WARNS not in _log(m, monkeypatch, h, route="claude-self")


def test_other_reasons_are_not_looked_at(m, monkeypatch):
    assert WARNS not in _log(m, monkeypatch, OFF, *START, why="load")


def test_a_close_keeps_its_starts_reason(m, monkeypatch):
    _log(m, monkeypatch, FIRST, *START)
    tid = m.log()[-1]["task_id"]
    assert WARNS not in _log(m, monkeypatch, OFF, "--for", tid, "--checked", "suite")
