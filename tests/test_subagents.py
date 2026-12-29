"""Followers at work with no start row take a slot too (subagents.py)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import os
import time

import pytest

import session
import subagents
from test_follower_counts import _env, _start, four, m  # noqa: F401  (fixtures)

WORKS = {"type": "assistant", "message": {"content": [
    {"type": "tool_use", "name": "Bash"}], "stop_reason": "tool_use"}}
RESULT = {"type": "user", "message": {"content": [{"type": "tool_result"}]}}
ANSWERS = {"type": "assistant", "message": {"content": [
    {"type": "thinking"}, {"type": "tool_use", "name": "SubagentHandback"}],
    "stop_reason": "tool_use"}}
SAYS = {"type": "assistant", "message": {"content": [{"type": "text"}], "stop_reason": "end_turn"}}


def _agent(repo, name, *rows, silent=0, kind="general-purpose", cwd=None):
    root = f"/src/{repo}"
    at = session.PROJECTS_DIR / session.repo_key(root) / "sid" / "subagents" / f"agent-{name}.jsonl"
    at.parent.mkdir(parents=True, exist_ok=True)
    at.write_text("".join(json.dumps({"cwd": cwd or root, **r}) + "\n" for r in rows or [WORKS]))
    at.with_suffix(".meta.json").write_text(json.dumps({"agentType": kind}))
    os.utime(at, (time.time() - silent,) * 2)
    return at


def _followers(m):
    code, out, _ = m.run("followers")
    return code, out


def test_one_with_no_start_row_takes_a_slot(m, four):
    _agent("warrz", "a", WORKS, RESULT)
    _agent("warrz", "b", cwd="/src/warrz/web")
    code, out = _followers(m)
    assert code == 0 and "2 more may start now" in out
    assert "2 open: warrz 2 (no start row, no start row)" in out


def test_one_with_a_start_row_takes_one_slot(m, four):
    _start("warrz", "t1")
    _agent("warrz", "a")
    assert "1 open: warrz 1 (t1)" in _followers(m)[1]
    _agent("warrz", "b")
    assert "2 open: warrz 2 (t1, no start row)" in _followers(m)[1]
    _agent("mates", "c")
    assert "1 more may start now" in _followers(m)[1]


@pytest.mark.parametrize("how", [
    {"rows": [WORKS, RESULT, ANSWERS, RESULT]}, {"rows": [WORKS, RESULT, SAYS]},
    {"rows": [WORKS], "silent": 700}, {"rows": [WORKS], "kind": "web-fetch"}])
def test_one_that_is_over_or_only_looks_something_up_takes_none(m, four, how):
    rows = how.pop("rows")
    _agent("warrz", "a", *rows, **how)
    assert "none open" in _followers(m)[1]


def test_one_that_goes_on_after_its_answer_counts_again(m, four):
    _agent("warrz", "a", WORKS, ANSWERS, RESULT, {"type": "user", "message": {"content": "more"}},
           WORKS)
    assert "warrz 1 (no start row)" in _followers(m)[1]


def test_a_broken_transcript_stops_nothing(m, four):
    at = _agent("warrz", "a")
    at.write_text("{broken\n" + at.read_text() + '{"type": "assi')
    at.with_suffix(".meta.json").unlink()
    assert "warrz 1 (no start row)" in _followers(m)[1]


def test_its_own_start_row_may_come_after_it(m, monkeypatch, four):
    """The row is often written right after the launch: that follower is then at work already."""
    started = []
    monkeypatch.setattr(subagents, "running", lambda now=None: {
        (session.repo_key(m.root), "x"): len(started) + 4})
    code, _, err = m.run("log-route", "claude-subagent", "t", "r", "--outcome", "started",
                         "--model", "haiku")
    assert code == 0, err
    started.append(1)
    code, _, err = m.run("log-route", "claude-subagent", "t", "r", "--outcome", "started",
                         "--model", "haiku")
    assert code == 1 and "every slot taken" in err
