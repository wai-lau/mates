"""Small fixes from the daily retro: send's ending and Check line, discard --fixed's reminder,
log-route's warnings, and the retro keeping the lead's briefs whole."""
import pytest

from cli_harness import Mates, _asst, _env, _lead_transcript, _usage  # noqa: F401  (_env is an autouse fixture)
from test_retro_cmd import Retro
from test_retro_messages import _sent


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


def test_log_route_warns_when_the_repo_is_the_home_folder(m, monkeypatch):
    import os
    monkeypatch.setenv("MATES_ROOT", os.path.expanduser("~"))
    code, _, err = m.run("log-route", "claude-self", "s", "r")
    assert code == 0 and "home folder" in err


def test_log_route_reads_this_session_s_own_transcript(m, monkeypatch):
    import json
    import time

    import session
    now = time.time()
    d = session.PROJECTS_DIR / "some-other-key"  # wherever Claude Code keeps it: found by the session id
    d.mkdir(parents=True)
    (d / "sid-123.jsonl").write_text(json.dumps(_asst(now - 5, "a", None, _usage(7, 0, 3, 0))) + "\n")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sid-123")
    assert m.run("log-route", "claude-self", "s", "r")[0] == 0
    rec = m.log()[-1]
    assert rec["lead_tokens"] == 10 and rec["lead_measure"] == "since the session began"


def test_log_route_says_unmeasured_without_a_transcript(m, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "no-such-session")
    assert m.run("log-route", "claude-self", "s", "r")[0] == 0
    assert m.log()[-1]["lead_measure"] == "unmeasured"


def test_log_route_records_a_follower_s_own_tokens(m):
    assert m.run("log-route", "claude-subagent", "s", "r", "--model", "sonnet", "--worker-tokens", "94210")[0] == 0
    rec = m.log()[-1]
    assert (rec["model"], rec["worker_tokens"]) == ("sonnet", 94210)


def test_discard_withdrawn_is_not_a_qwen_failure(m):
    m.send()
    code, _, err = m.run("discard", 1, "--withdrawn")
    assert code != 0 and "--cause" in err
    assert m.run("discard", 1, "--withdrawn", "--cause", "CPU pressure 28%: Spire sims")[0] == 0
    rec = m.log()[-1]
    assert (rec["outcome"], rec["cause"]) == ("withdrawn", "CPU pressure 28%: Spire sims")


def test_a_qwen_row_records_its_base_and_whether_the_lead_moved(m):
    m.send()
    base = m.task()["base"]
    assert m.run("discard", 1, "--failed")[0] == 0
    rec = m.log()[-1]
    assert rec["base"] == base and rec["lead_moved"] is False
    m.send()
    (m.root / "lead.txt").write_text("x")
    m.git("add", "lead.txt"); m.git("commit", "-qm", "lead work after the send")
    assert m.run("discard", 1, "--failed")[0] == 0
    assert m.log()[-1]["lead_moved"] is True


def test_log_route_warns_when_a_self_row_measures_hours(m, monkeypatch):
    """The retro for 11-30: two self rows each took 1.1M tokens of hours of unrelated, unlogged work."""
    import time as _time
    _lead_transcript(m, [])  # row one measured: a row that did not starts no window
    assert m.run("log-route", "claude-self", "one", "r")[0] == 0
    real = _time.time
    monkeypatch.setattr(_time, "time", lambda: real() + 2 * 3600)
    code, _, err = m.run("log-route", "claude-self", "two", "r")
    assert code == 0 and "h of the lead's work since the previous row" in err
    monkeypatch.setattr(_time, "time", lambda: real() + 600)
    assert "since the previous row; if other" not in m.run("log-route", "claude-self", "three", "r")[2]
