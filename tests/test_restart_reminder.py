"""After a pane restart, `mates answer` without --sendback reminds the lead to resend the
whole brief (the retro for 11-30: a lead resumed a restarted pane with two plain 'continue's)."""
import pytest

from cli_harness import Mates, _env  # noqa: F401  (_env is an autouse fixture)


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


def test_answer_after_a_restart_reminds_to_resend_the_brief(m):
    m.send("TASK-BRIEF fix a.txt")
    m.ses("ses_1")
    code, _, err = m.run("restart", 1)
    assert code == 0, err
    code, _, err = m.run("answer", 1, "continue")
    assert code == 0, err
    assert "restarted" in err and "--sendback" in err


def test_a_sendback_clears_the_reminder(m):
    m.send("TASK-BRIEF fix a.txt")
    m.ses("ses_1")
    assert m.run("restart", 1)[0] == 0
    code, _, err = m.run("answer", 1, "--sendback", "goal: fix a.txt; files: a.txt; check: test -f a.txt")
    assert code == 0, err
    assert "--sendback" not in err
    code, _, err = m.run("answer", 1, "continue")
    assert code == 0 and "restarted" not in err


def test_no_reminder_without_a_restart(m):
    m.send("TASK-BRIEF fix a.txt")
    code, _, err = m.run("answer", 1, "continue")
    assert code == 0 and "restarted" not in err
