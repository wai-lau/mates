"""Small fixes from the daily retro: send's ending and Check line, discard --fixed's reminder,
log-route's warnings, and the retro keeping the lead's briefs whole."""
import pytest

from test_cli import Mates, Retro, _env, _sent  # noqa: F401  (_env is an autouse fixture)


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


@pytest.fixture
def rt(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MATES_LEAD", raising=False)
    return Retro(tmp_path, monkeypatch, capsys)


def _check_send(m, cmd, text="fix a.txt"):
    return m.run("send", 1, "--reason", "clear check", "--files", "a.txt", "--check", cmd, text)


def test_send_tells_qwen_not_to_add_credit_lines(m):
    m.send("fix a.txt")
    assert "attribution" in m.buffers()[-1] and "Co-Authored-By" in m.buffers()[-1]


def test_send_does_not_repeat_a_check_line_the_brief_ends_with(m):
    code, _, err = _check_send(m, "test -f done.txt", "fix a.txt\n\nCheck: test -f done.txt\n")
    assert code == 0, err
    assert m.buffers()[-1].count("Check:") == 1


def test_send_still_adds_a_check_line_when_the_brief_has_none(m):
    assert _check_send(m, "test -f done.txt")[0] == 0
    assert m.buffers()[-1].count("Check:") == 1


def test_send_check_warns_about_a_file_missing_on_the_base(m):
    code, _, err = _check_send(m, "test -f nope/missing.py")
    assert code == 0 and "nope/missing.py" in err and "base" in err


def test_send_check_does_not_warn_about_a_file_on_the_base(m):
    m.lead_commit("ok.py", "x = 1\n")
    code, _, err = _check_send(m, "test -f ok.py && test -f done.txt")
    assert code == 0 and "ok.py" not in err


def test_discard_fixed_reminds_the_lead_to_log_its_part(m):
    m.send()
    tid = m.task()["id"]
    assert m.run("diff", 1)[0] == 0
    code, out, _ = m.run("discard", 1, "--fixed", "--share", "70")
    assert code == 0 and f"mates log-route claude-self --for {tid}" in out


def test_log_route_warns_when_an_accepted_close_is_pending(m):
    code, _, err = m.run("log-route", "claude-self", "fix, review PENDING", "r")
    assert code == 0 and "pending" in err.lower()
    code, _, err = m.run("log-route", "claude-self", "fix done", "r")
    assert code == 0 and "pending" not in err.lower()


def test_retro_keeps_the_leads_brief_whole(rt):
    rt.line("2026-11-09")
    _sent(rt, "2026-11-09T10:00:00", "Fix it. " + "detail " * 600 + "BRIEF-END")
    assert rt.run("--date", "2026-11-09")[0] == 0
    s = rt.calls()[0]["stdin"]
    assert "BRIEF-END" in s and "[cut]" not in s
