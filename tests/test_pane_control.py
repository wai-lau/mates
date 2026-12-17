"""`mates interrupt N` and `mates new N`: stop a pane's reply, start a fresh OpenCode session.
Leads typed raw tmux into Qwen panes for both before mates had a command for them."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import time

import cli
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, IDLE_FOOTER, SPIN_FOOTER, _capture, _escape_presses, _escapes
from cli_harness import _stopped, _used_screen
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


def _busy_task(m):
    """A task whose reply is running: the spinner shows and the paste is old."""
    m.send()
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = time.time() - 600
    session.save(str(m.root), st)


def _pastes(m):
    return [c for c in m.tmux_calls() if c.startswith("paste-buffer")]


# --- interrupt -------------------------------------------------------------------------------

def test_interrupt_on_an_idle_pane_presses_nothing(m):
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    code, out, err = m.run("interrupt", 1)
    assert code == 0, err
    assert "idle" in out and _escape_presses(m) == 0 and m.log() == []


def test_interrupt_stops_the_reply_and_keeps_the_task_open(m):
    _busy_task(m)
    task_id = m.task()["id"]
    _escapes(m)
    code, out, err = m.run("interrupt", 1)
    assert code == 0, err
    assert "stopped" in out and _escape_presses(m) == 2 and _stopped(m)
    assert m.task() is not None and m.task()["id"] == task_id  # the lead answers or sends back
    rows = [r for r in m.log() if r.get("event") == "interrupt"]
    assert len(rows) == 1 and rows[0]["route"] == "pane" and rows[0]["outcome"] == "closed"
    assert rows[0]["pane"] == 1


def test_interrupt_logs_why_and_how_long_the_reply_ran(m):
    _busy_task(m)
    _escapes(m)
    code, _, err = m.run("interrupt", 1, "--reason", "wrong\nfile")
    assert code == 0 and "--reason" not in err
    row = m.log()[-1]
    assert row["reason"] == "stopped the reply: wrong file" and 600 <= row["reply_s"] < 660


def test_interrupt_without_a_reason_works_and_asks_for_one(m):
    _busy_task(m)
    _escapes(m)
    code, _, err = m.run("interrupt", 1)
    assert code == 0 and "--reason" in err and m.log()[-1]["reason"] == "stopped the reply"


def test_interrupt_fails_in_one_line_when_the_reply_goes_on(m, monkeypatch):
    monkeypatch.setattr(cli, "STOP_S", 0.5)
    monkeypatch.setattr(cli, "STOP_ARM_S", 0.3)
    _busy_task(m)  # nothing stops the reply
    code, _, err = m.run("interrupt", 1)
    assert code == 1 and "still replying" in err and len(err.strip().splitlines()) == 1
    assert m.task() is not None


def test_interrupt_refuses_a_pane_without_qwen(m):
    _busy_task(m)
    m.live(False)
    code, _, err = m.run("interrupt", 1)
    assert code != 0 and "not running qwen" in err and _escape_presses(m) == 0


# --- new -------------------------------------------------------------------------------------

def test_new_types_the_slash_command_not_a_chat_message(m):
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    code, out, err = m.run("new", 1)
    assert code == 0, err
    assert m.buffers() == ["/new"]  # no "[from Claude]": OpenCode runs it as a command
    keys = ("load-buffer", "paste-buffer", "send-keys")
    calls = [c for c in m.tmux_calls() if c.split()[0] in keys]
    assert calls[-3:] == ["load-buffer -b mates-1 -", "paste-buffer -p -d -b mates-1 -t %1",
                          "send-keys -t %1 Enter"]
    assert "new OpenCode session" in out


def test_new_refuses_a_busy_pane(m):
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    code, _, err = m.run("new", 1)
    assert code != 0 and "mates interrupt 1 first" in err and m.buffers() == []


def test_new_refuses_a_pane_with_an_open_task(m):
    m.send()
    n = len(m.buffers())
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    code, _, err = m.run("new", 1)
    assert code != 0 and "merge or discard first" in err and len(m.buffers()) == n
    assert m.task() is not None


def test_new_refuses_typed_text_and_clears_with_the_flag(m):
    _capture(m, _used_screen(["  ┃", "  ┃  half a sentence", "  ┃"], IDLE_FOOTER))
    code, _, err = m.run("new", 1)
    assert code != 0 and "half a sentence" in err and "--clear-box" in err and m.buffers() == []
    (m.t / "on-any").write_text(
        f"#!/bin/sh\ngrep -q BSpace '{m.t}/tmux.log' && cp '{m.t}/empty' '{m.t}/capture'\nexit 0\n")
    (m.t / "on-any").chmod(0o755)
    (m.t / "empty").write_text(_used_screen(EMPTY_BOX, IDLE_FOOTER))
    code, _, err = m.run("new", 1, "--clear-box")
    assert code == 0, err
    assert m.buffers() == ["/new"]


def test_new_refuses_a_narrow_pane(m):
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    (m.t / "pane-width").write_text("1 30\n")
    code, _, err = m.run("new", 1)
    assert code != 0 and "too narrow" in err and m.buffers() == []


def test_new_drops_the_old_session_so_the_next_wait_reads_the_new_one(m):
    """OpenCode writes the new session's row only with its first message (docs/mates-probe.md),
    so the old one is still the newest row after `/new`. A `send --continue` then recorded the
    old id as the task's session, and wait read that quiet session as busy until timeout."""
    now = time.time()
    m.ses("ses_old", updated_s=now - 100)
    m.msg("ses_old", "user", now - 120)
    m.msg("ses_old", "assistant", now - 110, completed_s=now - 100, finish="stop")
    st = m.state()
    st["qwens"][0]["opencode_session"] = "ses_old"
    session.save(str(m.root), st)
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    code, _, err = m.run("new", 1)
    assert code == 0, err
    assert m.state()["qwens"][0]["opencode_session"] is None
    m.send("next", "--continue")
    t = m.task()["paste_ts"]
    m.ses("ses_new", updated_s=t + 2)
    m.msg("ses_new", "user", t + 0.5)
    m.msg("ses_new", "assistant", t + 1, completed_s=t + 2, finish="stop")
    assert m.run("wait", 1, "--timeout", "2")[1] == "idle\n"
