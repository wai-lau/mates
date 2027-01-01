"""`mates wait`: done, question, idle, timeout and the stops that follow when OpenCode keeps a Qwen going."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import os
import sqlite3
import subprocess
import time

import pytest

import cli
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, IDLE_FOOTER, SPIN_FOOTER, _capture, _escape_presses, _escapes, _stopped, _used_screen
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)
from test_opencode_panel import ONLY_PANEL


def test_wait_done(m):
    m.send()
    (m.wt / ".mates").mkdir(exist_ok=True)
    (m.wt / ".mates" / "done.md").write_text("a.txt: fixed\ntest status: passed\n" + "x" * 3000)
    code, out, _ = m.run("wait", 1, "--timeout", "5")
    assert code == 0 and out.startswith("done: a.txt: fixed\ntest status: passed\n")
    assert len(out) == len("done: ") + cli.TEXT_MAX + 1


def test_wait_question(m):
    m.send()
    (m.wt / ".mates").mkdir(exist_ok=True)
    (m.wt / ".mates" / "question.md").write_text("Which function?\n")
    assert m.run("wait", 1, "--timeout", "5")[1] == "question: Which function?\n"


def test_wait_refuses_linked_protocol_file(m):
    m.send()
    secret = m.t / "secret"
    secret.write_text("PRIVATE\n")
    (m.wt / ".mates").mkdir(exist_ok=True)
    (m.wt / ".mates" / "done.md").symlink_to(secret)
    code, out, err = m.run("wait", 1, "--timeout", "5")
    assert code != 0 and "PRIVATE" not in out + err


def test_wait_dead_pane(m):
    m.send()
    m.no_panes()
    m.lead_pane()
    assert m.run("wait", 1, "--timeout", "5")[1] == "dead\n"
    assert m.state()["qwens"][0]["closed"] is True


def test_wait_failed_pane(m):
    m.send()
    m.no_panes()
    m.pane("%1", 1, failed=True)
    assert m.run("wait", 1, "--timeout", "5")[1] == "failed\n"


def test_wait_idle(m):
    m.on_enter_creates_session("ses_1")
    m.send()
    t = m.task()["paste_ts"]
    m.msg("ses_1", "user", t + 0.5)
    m.msg("ses_1", "assistant", t + 1, completed_s=t + 2, finish="stop")
    assert m.run("wait", 1, "--timeout", "5")[1] == "idle\n"


def test_wait_not_idle_right_after_send(m):
    m.ses("ses_1", updated_s=time.time() - 50)
    m.msg("ses_1", "assistant", time.time() - 60, completed_s=time.time() - 50, finish="stop")  # the last reply
    m.send("next", "--continue")
    assert m.run("wait", 1, "--timeout", "0.2")[1] == "timeout\n"


def test_wait_timeout(m):
    m.on_enter_creates_session("ses_1")
    m.send()
    m.msg("ses_1", "user", time.time())
    t0 = time.time()
    code, out, _ = m.run("wait", 1, "--timeout", "0.3")
    assert (code, out) == (1, "timeout\n") and time.time() - t0 < 2


def test_answer_clears_stale_done(m):
    m.send()
    (m.wt / ".mates").mkdir(exist_ok=True)
    (m.wt / ".mates" / "question.md").write_text("Which function?\n")
    (m.wt / ".mates" / "done.md").write_text("stale\n")
    code, out, err = m.run("answer", 1, "add(), in a.txt")
    assert code == 0, err
    assert not (m.wt / ".mates" / "question.md").exists() and not (m.wt / ".mates" / "done.md").exists()
    assert m.buffers()[-1] == "[from Claude] add(), in a.txt\n" + cli.ASK_SUFFIX.format(worktree=m.wt)
    t = m.task()
    assert t["questions"] == [{"q": "Which function?", "a": "add(), in a.txt"}] and t["attempts"] == 1
    assert m.log() == []


def test_answer_sendback_counts_attempt(m):
    m.send()
    (m.wt / "a.txt").write_text("wrong\n")
    assert m.run("check", 1, "--", "true")[0] == 0
    assert m.run("diff", 1)[0] == 0
    assert m.task()["checked_tree"] and m.task()["diffed_tree"]
    code, _, err = m.run("answer", 1, "--sendback", "the result must be b")
    assert code == 0, err
    t = m.task()
    assert t["attempts"] == 2 and t["checked_tree"] is None and t["diffed_tree"] is None
    assert t["attempt_ts"] >= t["sent_ts"]
    (rec,) = m.log()
    assert (rec["outcome"], rec["attempts"], rec["pane"], rec["route"]) == ("sent-back", 1, 1, "qwen")
    assert "discard 1" in err


# --- wait stops a Qwen that only OpenCode kept going (docs/bugs.md, 2026-11-16: Qwen wrote done.md
# at 19:22; at 19:27 OpenCode compacted its context and, as after every automatic compaction, sent
# itself an empty user message and then its continue line. Qwen worked on for three hours, and
# `mates wait` timed out after four with the work long done).

OPENCODE_CONTINUE = "Continue if you have next steps, or stop and ask for clarification if you are unsure how to proceed."


def _replying_after(m, name="done.md", text="a.txt: fixed\n"):
    """The task's chat: the lead's brief, then Qwen's protocol file (5 minutes ago), and the
    reply still running with the spinner up. Returns now."""
    m.on_enter_creates_session("ses_1")
    m.send()
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = time.time() - 600
    session.save(str(m.root), st)
    t = time.time()
    m.msg("ses_1", "user", t - 590)  # the brief
    m.msg("ses_1", "assistant", t - 589, completed_s=t - 400, finish="tool-calls")
    (m.wt / ".mates").mkdir(exist_ok=True)
    f = m.wt / ".mates" / name
    f.write_text(text)
    os.utime(f, (t - 300, t - 300))
    m.msg("ses_1", "assistant", t - 299)  # the turn that wrote it, still running
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    return t


def _continued_after(m, name="done.md", text="a.txt: fixed\n"):
    """... then OpenCode compacts and continues Qwen with its own two user messages."""
    t = _replying_after(m, name, text)
    m.msg("ses_1", "user", t - 240, parts=[{"type": "compaction", "auto": True}])
    m.msg("ses_1", "assistant", t - 239, completed_s=t - 200, finish="stop", mode="compaction",
          agent="compaction", summary=True)
    m.msg("ses_1", "user", t - 199, parts=[{"type": "text", "text": OPENCODE_CONTINUE, "synthetic": True}])
    m.msg("ses_1", "assistant", t - 198)  # Qwen works on
    return t


@pytest.mark.parametrize(("name", "word", "text"), [("done.md", "done", "a.txt: fixed\n"),
                                                    ("question.md", "question", "Which function?\n")])
def test_wait_stops_a_pane_only_opencode_kept_going(m, name, word, text):
    _continued_after(m, name, text)
    _escapes(m)
    code, out, err = m.run("wait", 1, "--timeout", "5")
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == f"{word}: {text.strip()}"
    assert len(lines) == 2 and lines[1].startswith("mates: stopped Qwen pane 1") and "compact" in lines[1]
    assert _escape_presses(m) == 2 and _stopped(m)


@pytest.mark.parametrize("parts", [
    [{"type": "text", "text": "[from Claude] also fix b.txt"}],  # a lead's message
    [{"type": "text", "text": "Wai typed this to Qwen"}],         # Wai's own
    [{"type": "file", "mime": "image/png", "url": "data:x"}],     # a pasted image, no text
])
def test_wait_keeps_waiting_after_a_real_message(m, parts):
    t = _continued_after(m)
    m.msg("ses_1", "user", t - 100, parts=parts)
    m.msg("ses_1", "assistant", t - 99)
    _escapes(m)
    code, out, err = m.run("wait", 1, "--timeout", "0.5")
    assert (code, out) == (1, "timeout\n") and _escape_presses(m) == 0
    assert "Wai typed" not in out + err  # a message's text is only classified, never printed


def test_wait_keeps_waiting_while_qwen_finishes_its_reply(m):
    """done.md and no user message since: Qwen is still in the turn that wrote it."""
    _replying_after(m)
    _escapes(m)
    code, out, _ = m.run("wait", 1, "--timeout", "0.5")
    assert (code, out) == (1, "timeout\n") and _escape_presses(m) == 0


def test_wait_presses_nothing_into_a_pane_without_qwen(m):
    _continued_after(m)
    _escapes(m)
    m.live(False)
    code, out, _ = m.run("wait", 1, "--timeout", "0.5")
    assert (code, out) == (1, "timeout\n") and _escape_presses(m) == 0


def test_wait_reports_done_when_the_stop_fails(m, monkeypatch):
    monkeypatch.setattr(cli, "STOP_S", 0.5)
    monkeypatch.setattr(cli, "STOP_ARM_S", 0.3)
    _continued_after(m)  # nothing stops the reply
    code, out, err = m.run("wait", 1, "--timeout", "5")
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == "done: a.txt: fixed"
    assert len(lines) == 2 and lines[1].startswith("mates: Qwen pane 1 is still running")


# --- idle needs the database to agree (human-music, 2026-11-16 ~23:40: `mates wait 1` and `mates
# wait 2` each printed idle while both panes were mid-reply, tool calls still landing: with the
# input box on screen and the paste grace over, screen reads that missed the spinner decided
# alone). A spinner seen is still busy at once. Without one, a reply mid-step in the task's chat
# (its newest assistant message unfinished, or a step that ended in tool calls) is busy, unless
# the OpenCode now in the pane did not write it (a killed pane's reply: ffdcb50) or it has been
# quiet for MID_REPLY_S.

SPIN_CUT = ["   ⬝⬝⬝⬝■■■■  esc"]  # a narrow pane cuts the footer: "interrupt" is not on screen


def _mid_step(m, footer=IDLE_FOOTER, ago=60, completed_ago=None, **reply):
    """A task sent 10 minutes ago whose newest reply row is `reply` (written `ago` s ago), with
    the screen showing `footer` under the input box."""
    m.on_enter_creates_session("ses_1")
    m.send()
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = time.time() - 600
    session.save(str(m.root), st)
    t = time.time()
    m.msg("ses_1", "user", t - ago - 10)  # the brief
    m.msg("ses_1", "assistant", t - ago, completed_s=None if completed_ago is None else t - completed_ago, **reply)
    _capture(m, _used_screen(EMPTY_BOX, footer))


def _q1(m):
    return m.state()["qwens"][0]


def test_no_spinner_and_a_step_that_ended_in_tool_calls_reads_busy(m):
    _mid_step(m, IDLE_FOOTER, completed_ago=40, finish="tool-calls")
    assert cli.screen_busy("%1") is False and cli.busy(_q1(m), m.db, "%1") is True


def test_a_cut_footer_still_shows_the_spinner_glyphs(m):
    """A narrow pane cuts or wraps the words; the progress glyphs alone mark a running reply."""
    _mid_step(m, SPIN_CUT, completed_ago=40, finish="tool-calls")
    assert cli.screen_busy("%1") is True and cli.busy(_q1(m), m.db, "%1") is True
    assert m.run("wait", 1, "--timeout", "0.5")[1] == "timeout\n"


def test_no_spinner_and_an_unfinished_reply_reads_busy(m):
    _mid_step(m)  # streaming, or queued for the shared model slot
    assert m.run("wait", 1, "--timeout", "0.5")[1] == "timeout\n"
    code, _, err = m.run("check", 1, "--", "true")
    assert code != 0 and "busy" in err


def test_a_panel_over_the_whole_chat_does_not_hide_a_long_quiet_reply(m):
    """At 41 columns neither box nor spinner shows; a slow reload kept the chat quiet for over
    STALE_S and `wait` said idle mid-reply (2026-12-31)."""
    _mid_step(m, ago=session.STALE_S + 60)
    _capture(m, ONLY_PANEL)
    assert cli.busy(_q1(m), m.db, "%1", since=time.time() - 600) is True
    assert m.run("wait", 1, "--timeout", "0.5")[1] == "timeout\n"


def test_a_panel_over_the_whole_chat_still_reads_idle_after_the_reply(m):
    _mid_step(m, completed_ago=40, finish="stop")
    _capture(m, ONLY_PANEL)
    assert m.run("wait", 1, "--timeout", "5")[1] == "idle\n"


def test_no_spinner_and_a_finished_reply_reads_idle(m):
    _mid_step(m, completed_ago=40, finish="stop")
    assert cli.busy(_q1(m), m.db, "%1") is False
    assert m.run("wait", 1, "--timeout", "5")[1] == "idle\n"


def test_a_step_stopped_by_escape_reads_idle(m):
    _mid_step(m, completed_ago=40, finish="tool-calls", error={"name": "MessageAbortedError"})
    assert m.run("wait", 1, "--timeout", "5")[1] == "idle\n"


def _loop_view(m):
    """Qwen replaces `message` in OpenCode's database with a view that never ends."""
    con = sqlite3.connect(m.db)
    con.execute("DROP TABLE message")
    con.execute("CREATE VIEW message AS WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r) "
                "SELECT x AS id, 's' AS session_id, x AS time_created, x AS time_updated, '{}' AS data FROM r")
    con.commit()
    con.close()


def test_a_hostile_database_does_not_hang_wait_or_the_reaper(m, capsys):
    _mid_step(m, IDLE_FOOTER, completed_ago=40, finish="stop")
    _loop_view(m)
    t0 = time.time()
    code, out, err = m.run("wait", 1, "--timeout", "0.5")  # no spinner, the database unreadable: the screen decides
    assert code in (0, 1) and out in ("idle\n", "timeout\n") and "Traceback" not in err
    assert cli._newest_message_time(_q1(m), m.db) is None  # the reaper leaves the pane alone
    assert "cannot read" in capsys.readouterr().err
    cli._costs(m.root, _q1(m), {"attempt_ts": t0 - 5})  # costs: tokens unknown, no crash
    assert time.time() - t0 < 30


def test_a_reply_a_killed_pane_left_reads_idle(m):
    """spire, 2026-11-12: a killed pane's unfinished reply made send refuse the fresh pane."""
    _mid_step(m)
    assert cli.busy(_q1(m), m.db, "%1") is True  # the pane's process start unknown: the reply may be live
    proc = subprocess.Popen(["sleep", "60"])  # the pane's process, started after the reply's last write
    try:
        (m.t / "pane-pid").write_text(f"{proc.pid}\n")
        assert cli.busy(_q1(m), m.db, "%1") is False
        lines = m.run("wait", 1, "--timeout", "5")[1].splitlines()
        assert lines[0] == "idle" and len(lines) == 2
        assert "started again" in lines[1] and "mates answer 1 --sendback" in lines[1]
    finally:
        proc.kill()
        proc.wait()


@pytest.mark.parametrize("task, reply", [
    (True, {"completed_ago": 50, "finish": "stop"}),  # it had answered before the restart
    (False, {})])  # a chat: no task to send again
def test_a_restarted_pane_with_nothing_cut_off_is_only_idle(m, task, reply):
    _mid_step(m, **reply)
    if not task:
        st = m.state()
        st["qwens"][0]["task"] = None
        session.save(str(m.root), st)
    proc = subprocess.Popen(["sleep", "60"])
    try:
        (m.t / "pane-pid").write_text(f"{proc.pid}\n")
        assert m.run("wait", 1, "--timeout", "5")[1] == "idle\n"
    finally:
        proc.kill()
        proc.wait()


def test_a_reply_quiet_for_half_an_hour_reads_idle(m, monkeypatch):
    _mid_step(m, ago=cli.MID_REPLY_S + 60)
    # the pane is older than the reply, so no restart cut it off
    monkeypatch.setattr(cli.screen, "_pane_started", lambda pane: time.time() - 2 * cli.MID_REPLY_S)
    assert m.run("wait", 1, "--timeout", "5")[1] == "idle\n"


def test_tests_never_reach_the_real_audit_log_or_state(tmp_path):
    """The autouse fixture in conftest.py points both at this test's own folder."""
    assert cli.LOG.is_relative_to(tmp_path) and session.STATE_DIR.is_relative_to(tmp_path)


# --- answer and wait on a pane with no open task: chat (owner decision, 2026-12-13).

def test_answer_without_task_chats(m):
    code, out, err = m.run("answer", 1, "--purpose", "a status", "how is it going")
    assert code == 0, err
    assert m.buffers()[-1] == "[from Claude] how is it going"
    (rec,) = m.log()
    assert (rec["event"], rec["route"], rec["pane"]) == ("chat", "pane", 1)
    assert m.state()["qwens"][0].get("task") is None


@pytest.mark.parametrize("flags", [("--sendback", "text"), ("--update", "x")])
def test_answer_without_task_refuses_sendback_and_update(m, flags):
    code, _, err = m.run("answer", 1, *flags)
    assert code != 0 and "--sendback and --update" in err and m.buffers() == []


def test_wait_without_task_returns_on_idle(m):
    assert m.run("answer", 1, "--purpose", "a greeting", "hello")[0] == 0
    m.ses("ses_1")
    t = m.state()["qwens"][0]["chat_ts"]
    m.msg("ses_1", "user", t + 0.5)
    m.msg("ses_1", "assistant", t + 1, completed_s=t + 2, finish="stop")
    assert m.run("wait", 1, "--timeout", "5")[1] == "idle\n"


# --- a stall names the CPU pressure, so a starved model is told from a stuck one -------------

def _stall(m, monkeypatch, psi=None, loadavg=None, task=True):
    """A pane 43 minutes silent, on a machine with the given readings (None: cannot be read);
    returns (code, out, err, the stall notifications)."""
    for attr, text in (("PSI_CPU", psi), ("LOADAVG", loadavg)):
        f = m.t / f"stall-{attr}"
        if text is not None:
            f.write_text(text)
        monkeypatch.setattr(cli.loadguard, attr, f)
    old = time.time() - 2600
    if task:
        m.on_enter_creates_session("ses_1")
        m.send("fix a.txt", "--despite-load")
    else:
        m.ses("ses_1", updated_s=old)
    st = m.state()
    if task:
        st["qwens"][0]["task"]["paste_ts"] = old
    else:
        st["qwens"][0]["chat_ts"] = old
    session.save(str(m.root), st)
    m.msg("ses_1", "user", old + 1)
    m.msg("ses_1", "assistant", old + 5, completed_s=old + 6, finish="tool-calls")
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    notes = []
    monkeypatch.setattr(cli, "_notify", lambda root, n, word, text="": notes.append((word, text)))
    code, out, err = m.run("wait", 1, "--timeout", "5")
    return code, out, [ln for ln in err.splitlines() if "wrote nothing" in ln], notes


def _psi(pct):
    return f"some avg10=1.00 avg60={pct:.2f} avg300=1.00 total=1\n"


def test_wait_stalled_under_high_pressure_advises_waiting(m, monkeypatch):
    code, out, (line,), ((word, text),) = _stall(m, monkeypatch, _psi(61.2))
    assert (code, out, word) == (0, "stalled\n", "stalled")
    assert "61.2%" in line and "43 minutes" in line
    assert "mates wait 1" in line and "discard" not in line
    assert "61.2%" in text and "43 minutes" in text


def test_wait_stalled_under_low_pressure_advises_discarding(m, monkeypatch):
    code, out, (line,), ((_, text),) = _stall(m, monkeypatch, _psi(12.0))
    assert (code, out) == (0, "stalled\n")
    assert "12.0%" in line and "mates discard 1 --share P" in line and "mates wait" not in line
    assert "12.0%" in text


def test_wait_stalled_with_nothing_readable_still_reports(m, monkeypatch):
    code, out, (line,), ((_, text),) = _stall(m, monkeypatch)
    assert (code, out) == (0, "stalled\n")
    assert "unreadable" in line and "mates discard 1" in line and "unreadable" in text


def test_wait_stalled_chat_has_no_task_to_discard(m, monkeypatch):
    code, out, (line,), _ = _stall(m, monkeypatch, _psi(12.0), task=False)
    assert (code, out) == (0, "stalled\n")
    assert "discard" not in line and "mates interrupt 1" in line and "12.0%" in line
