"""`mates log-correct ID "<text>"`: a row says itself what it got wrong, and no task is added."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)
import cli
import logrec
from cli_harness import _env, m  # noqa: F401  (fixtures)


def _row(m, summary="moved the parser"):
    assert m.run("log-route", "claude-self", summary, "small")[0] == 0
    return m.log()[-1]["task_id"]


def test_the_correction_joins_the_row_and_adds_none(m):
    tid = _row(m)
    before = m.log()
    code, out, _ = m.run("log-correct", tid, "only half\nof it moved")
    assert code == 0 and "only half of it moved" in out
    assert m.log() == [{**before[0], "correction": "only half of it moved"}]
    assert m.run("log-correct", tid, "the rest came later")[0] == 0
    assert m.log()[0]["correction"] == "only half of it moved; the rest came later"
    assert "corrected: only half" in m.run("log")[1]


def test_a_tasks_last_row_takes_it(m):
    tid = _row(m)
    logrec.append(cli.LOG, {**m.log()[0], "outcome": "failed"})
    assert m.run("log-correct", tid, "it did pass")[0] == 0
    assert ["correction" in r for r in m.log()] == [False, True]


def test_no_such_row_here_or_no_text_changes_nothing(m):
    tid = _row(m)
    logrec.append(cli.LOG, {**m.log()[0], "repo": "/elsewhere", "task_id": "abc"})
    before = m.log()
    for args in (("abc", "x"), ("nope", "x"), (tid, " ")):
        assert m.run("log-correct", *args)[0] == 2
    assert m.log() == before
