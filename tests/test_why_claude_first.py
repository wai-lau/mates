"""`--why claude-first` on a row while Claude does not come first (the retro for 2026-12-23: three
follower starts gave it with the switch saying otherwise; the one for 2026-12-26: four more rows,
past a warning): refused, nothing logged, and the reasons that fit are named."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import pytest

import usage
from cli_harness import _env, m  # noqa: F401  (fixtures)

OFF = {"on": True, "day": 3, "followers": 4, "left": 2.0, "claude_first": False}
FIRST = {**OFF, "left": 20.0, "claude_first": True}
TURBO = {**OFF, "endgame": True, "to_reset": 3600}


def _log(m, monkeypatch, h, *extra, route="claude-subagent", why="claude-first"):
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(h))
    n = len(m.log())
    code, _, err = m.run("log-route", route, "survey, haiku", "wide read", "--why", why, *extra)
    if code == 0:
        assert len(m.log()) == n + 1
        return True
    assert code == 2 and "Claude does not come first" in err and len(m.log()) == n
    assert "visual, no-check, look-only, load, few-line, design" in err
    return False


START = ("--outcome", "started", "--model", "haiku")


def test_it_is_refused_when_claude_does_not_come_first(m, monkeypatch):
    assert not _log(m, monkeypatch, OFF, *START)


def test_the_leads_own_work_is_held_to_it_too(m, monkeypatch):
    assert not _log(m, monkeypatch, OFF, route="claude-self")


@pytest.mark.parametrize("h", [FIRST, TURBO, {"on": False, "why": "no usable usage data"}])
def test_it_passes_when_it_holds_or_cannot_be_known(m, monkeypatch, h):
    assert _log(m, monkeypatch, h, route="claude-self")


def test_other_reasons_are_not_looked_at(m, monkeypatch):
    assert _log(m, monkeypatch, OFF, *START, why="load")


def test_a_close_keeps_its_starts_reason(m, monkeypatch):
    assert _log(m, monkeypatch, FIRST, *START)
    tid = m.log()[-1]["task_id"]
    assert _log(m, monkeypatch, OFF, "--for", tid, "--checked", "suite")


def test_work_begun_while_claude_came_first_may_say_so_once(m, monkeypatch):
    """The switch can turn while a task runs, and its row is logged at the end."""
    assert _log(m, monkeypatch, FIRST, route="claude-self")
    assert not _log(m, monkeypatch, OFF, *START)  # a start is logged as it begins
    assert _log(m, monkeypatch, OFF, route="claude-self")
    assert not _log(m, monkeypatch, OFF, route="claude-self")


def test_a_repo_without_qwen_by_the_owners_rule_has_its_own_reason(m, monkeypatch):
    """The retro for 2026-12-27: rows there said `design` for marking a PR ready."""
    assert _log(m, monkeypatch, OFF, route="claude-self", why="owner-rule")
    assert m.log()[-1]["why"] == "owner-rule"
