"""Follower rows beyond one start and one close (the retro for 2026-12-22): tokens added to a
logged close, a resumed run's own start, closes that do not fit, and starts long finished."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import threading

import pytest

import logrec
from cli_harness import _env, m  # noqa: F401  (fixtures)
from test_follower_counts import _started_id, four  # noqa: F401  (four is a fixture)


def _close(m, tid, summary="task, haiku", *extra):
    return m.run("log-route", "claude-subagent", summary, "r", "--for", tid, "--checked", "suite",
                 *extra)


@pytest.mark.parametrize("by", ["start", "close"])
def test_tokens_go_into_the_close_already_logged(m, four, by):
    tid = _started_id(m)
    _close(m, tid, "task, haiku", "--tokens-why", "no notice yet")
    before = m.log()
    code, out, err = m.run("log-tokens", tid if by == "start" else before[-1]["task_id"], 70000)
    assert code == 0, err
    after = m.log()
    assert len(after) == len(before) and after[:-1] == before[:-1]
    assert after[-1]["worker_tokens"] == 70000 and "tokens_why" not in after[-1]
    assert after[-1]["ts"] == before[-1]["ts"]
    code, _, err = m.run("log-tokens", tid, 5)
    assert code != 0 and "already has 70000" in err and m.log() == after


def test_tokens_need_a_close_and_a_real_count(m, four):
    tid = _started_id(m)
    before = m.log()
    code, _, err = m.run("log-tokens", tid, 5)
    assert code != 0 and "no follower close" in err
    assert m.run("log-tokens", tid, 0)[0] != 0 and m.log() == before


def test_amend_keeps_other_lines_and_loses_no_append(tmp_path):
    log = tmp_path / "log.jsonl"
    row = {"repo": "/r", "summary": "s", "route": "claude-self", "reason": "r",
           "outcome": "accepted"}
    logrec.write(log, row | {"task_id": "first"})
    with open(log, "a") as f:
        f.write("not json\n")

    def add(k):
        for i in range(40):
            logrec.write(log, row | {"task_id": f"{k}-{i}"})
    threads = [threading.Thread(target=add, args=(k,)) for k in range(3)]
    for t in threads:
        t.start()
    for i in range(1, 30):
        logrec.amend(log, lambda rows: rows[0], {"worker_tokens": i})
    for t in threads:
        t.join()
    lines = log.read_text().splitlines()
    assert len(lines) == 122 and lines[1] == "not json"
    assert json.loads(lines[0])["worker_tokens"] == 29
    assert not list(tmp_path.glob("*.tmp"))
