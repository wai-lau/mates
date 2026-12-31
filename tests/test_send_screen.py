"""What `mates send` reads off the pane before it acts: busy and idle screens, the input box, follow-up checks."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import time

import pytest

import cli
import screen
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, IDLE_FOOTER, SPIN_FOOTER, _capture, _during_base_check, _idle_since, _old_chat, _reap, _send_check, _used_screen
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


SPIN_WRAPPED = ["   ⬝⬝⬝⬝■■■■  esc", "   interrupt       35.3K (54%)  ctrl+p", "   commands"]


# a 63-column pane (2026-11-17): OpenCode wraps the spinner's words mid-word, beside other columns
SPIN_SPLIT = ["   ⬝⬝⬝⬝⬝⬝⬝⬝  esc   23.0K (3 ctrl+p", "             interr         commands", "             upt"]


def test_input_empty_used_session(m):
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    assert cli.input_empty("%1") is True
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    assert cli.input_empty("%1") is True


def test_input_not_empty_used_session(m):
    _capture(m, _used_screen(["  ┃", "  ┃  half a sentence Wai is typ", "  ┃"], IDLE_FOOTER))
    assert cli.input_empty("%1") is False
    _capture(m, _used_screen(["  ┃", "  ┃  line one", "  ┃  line two", "  ┃"], IDLE_FOOTER))
    assert cli.input_empty("%1") is False
    _capture(m, _used_screen(["  ┃", '  ┃  Run a command… "ls"', "  ┃"], IDLE_FOOTER))  # shell mode
    assert cli.input_empty("%1") is False


def test_send_accepts_used_pane_with_empty_box(m):
    m.ses("ses_1", updated_s=time.time() - 50)
    m.msg("ses_1", "assistant", time.time() - 60, completed_s=time.time() - 50, finish="stop")
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    m.send("next", "--continue")
    assert len(m.buffers()) == 1


def test_send_refuses_while_spinner(m):
    """Wai's own message to Qwen: OpenCode shows its spinner before the database has the reply."""
    m.ses("ses_1", updated_s=time.time() - 50)
    m.msg("ses_1", "assistant", time.time() - 60, completed_s=time.time() - 50, finish="stop")
    for footer in (SPIN_FOOTER, SPIN_WRAPPED, SPIN_SPLIT):
        _capture(m, _used_screen(EMPTY_BOX, footer))
        code, _, err = m.run("send", 1, "--reason", "r", "--continue", "task")
        assert code != 0 and "busy" in err and m.buffers() == []


def test_wait_spinner_is_not_idle(m):
    """A request queued for the one server slot writes nothing for minutes; the spinner shows it is live."""
    m.on_enter_creates_session("ses_1")
    m.send()
    old = time.time() - 1000
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = old
    session.save(str(m.root), st)
    m.msg("ses_1", "user", old + 1)  # quiet for longer than STALE_S
    for footer in (SPIN_FOOTER, SPIN_WRAPPED, SPIN_SPLIT):
        _capture(m, _used_screen(EMPTY_BOX, footer))
        assert m.run("wait", 1, "--timeout", "0.3")[1] == "timeout\n"
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    assert m.run("wait", 1, "--timeout", "5")[1] == "idle\n"


def test_mid_reply_outlasts_opencodes_request_timeout():
    """A request waits for the one shared model slot for up to OpenCode's headerTimeout with no
    database write (2026-11-17: 30 min of queueing read as idle); only past that is a reply dead."""
    import re as _re
    ms = int(_re.search(r'"headerTimeout": (\d+)', (cli.HERE.parent / "bin" / "qwen").read_text()).group(1))
    assert ms / 1000 < cli.MID_REPLY_S


def test_check_works_when_the_pane_is_gone(m):
    """A crashed or closed Qwen pane's work must still be checkable (a lead checked a pane
    that had died of a segfault, 2026-11-12): the screen is read only when the pane is live."""
    m.send()
    (m.wt / "a.txt").write_text("b\n")
    m.live(False)  # qwen no longer runs in the pane
    code, out, err = m.run("check", 1, "--", "cat a.txt")
    assert code == 0, err
    m.no_panes()  # the pane itself is gone
    code, out, err = m.run("check", 1, "--", "cat a.txt")
    assert code == 0, err


# --- send --check follow-ups (lead review of the Qwen version)

def test_send_check_still_starts_a_fresh_chat(m):
    assert _send_check(m, "test -f done.txt")[0] == 0
    bufs = m.buffers()
    assert bufs[0] == "/new" and bufs[1].startswith("[from Claude] ")


def test_merge_without_send_check_takes_any_passing_check(m):
    """Only a task sent with --check has a merge gate: without one, the check that passed last
    is the one that counts, however many failed before it."""
    m.send()
    (m.wt / "a.txt").write_text("b\n")
    assert m.run("check", 1, "--", "false")[0] != 0
    assert m.run("check", 1, "--", "true")[0] == 0
    assert m.run("diff", 1)[0] == 0
    code, _, err = m.run("merge", 1)
    assert code == 0, err
    assert m.log()[-1]["check"] == "true"


def test_send_check_runs_on_the_lead_tree(m):
    """The worktree can be behind the lead: the base run must see the lead's files."""
    m.lead_commit("new.txt", "x\n")  # the lead moved on after the worktree was made
    code, _, err = _send_check(m, "test -f new.txt")
    assert code != 0 and "proves nothing" in err


# --- a readable screen decides busy (once, send refused a fresh pane while a killed
# pane's reply looked live). When the pane is live and its input box is on screen, busy means
# the spinner shows. The database's rule counts only within PASTE_GRACE_S (30) of mates'
# own paste (the spinner takes a moment to appear) or when the screen cannot be read: a
# killed pane's unfinished reply, or a stray write to an old session, no longer reads busy.

def _stale_reply(m, age=20):
    m.ses("ses_old", updated_s=time.time() - age)
    m.msg("ses_old", "user", time.time() - age)  # unfinished, newer than STALE_S


def test_send_ignores_a_stale_reply_when_the_screen_is_idle(m):
    _stale_reply(m)
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    m.send("task")
    assert m.buffers()[-1].startswith("[from Claude] task")


def test_send_still_refuses_while_the_spinner_shows(m):
    _stale_reply(m)
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "busy" in err and m.buffers() == []


def test_unreadable_screen_keeps_the_database_rule(m):
    _stale_reply(m)  # the fixture's default screen has no input box border
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "busy" in err


def test_right_after_a_paste_the_database_counts(m, monkeypatch):
    m.on_enter_creates_session("ses_1")
    m.send("first")
    m.msg("ses_1", "user", time.time())  # the reply has not started; no spinner yet
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    code, _, err = m.run("answer", 1, "more")
    assert code != 0 and "busy" in err
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = time.time() - 31  # past PASTE_GRACE_S
    session.save(str(m.root), st)
    code, _, err = m.run("answer", 1, "more")
    assert code == 0, err


def test_wait_idle_when_the_screen_is_idle_despite_a_stale_reply(m):
    m.on_enter_creates_session("ses_1")
    m.send()
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = time.time() - 60
    session.save(str(m.root), st)
    m.msg("ses_1", "user", time.time() - 20)  # unfinished, recent: the database alone says busy
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    assert m.run("wait", 1, "--timeout", "5")[1] == "idle\n"


def test_check_runs_when_the_screen_is_idle_despite_a_stale_reply(m):
    m.send()
    (m.wt / "a.txt").write_text("b\n")
    _stale_reply(m)
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = time.time() - 60
    session.save(str(m.root), st)
    code, _, err = m.run("check", 1, "--", "cat a.txt")
    assert code == 0, err


def test_send_check_refuses_a_worktree_dirtied_during_the_base_check(m, monkeypatch):
    _during_base_check(m, monkeypatch, lambda: (m.wt / "a.txt").write_text("Wai's hand edit\n"))
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "false", "task")
    assert code != 0 and "not merged" in err and m.buffers() == []
    assert (m.wt / "a.txt").read_text() == "Wai's hand edit\n" and m.task() is None


def test_send_check_refuses_a_pane_that_got_busy_during_the_base_check(m, monkeypatch):
    m.ses("ses_1")
    _during_base_check(m, monkeypatch, lambda: m.msg("ses_1", "user", time.time()))
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "false", "task")
    assert code != 0 and "busy" in err and m.buffers() == [] and m.task() is None


def test_send_check_refuses_text_typed_during_the_base_check(m, monkeypatch):
    _during_base_check(m, monkeypatch, lambda: m.input("┃  half a sentence Wai is typ\n"))
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "false", "task")
    assert code != 0 and "input box" in err and m.buffers() == [] and m.task() is None


def test_send_check_refuses_a_pane_closed_during_the_base_check(m, monkeypatch):
    """The reaper killed the pane during the base check; send then pasted into a dead pane."""
    _during_base_check(m, monkeypatch, m.no_panes)
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "false", "task")
    assert code != 0 and "gone" in err and m.buffers() == [] and m.task() is None


def test_send_and_answer_stamp_idle_since_right_after_the_pane_check(m, monkeypatch):
    """So the reaper's 30-minute clock restarts before the long base check, not after."""
    _idle_since(m, 1900)
    seen = []
    real = cli.busy

    def spy(*a, **k):
        seen.append(m.state()["qwens"][0]["idle_since"])
        return real(*a, **k)
    monkeypatch.setattr(cli, "busy", spy)
    m.send()
    assert time.time() - seen[0] < 60
    _idle_since(m, 1900)
    assert m.run("answer", 1, "go")[0] == 0
    assert time.time() - seen[-1] < 60


def test_reaper_rechecks_the_fresh_entry_before_it_kills(m, monkeypatch):
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    real = cli.input_empty

    def send_stamps(pane):  # a send starts while the reaper looks, and stamps the clock
        session.update(str(m.root), lambda st: st["qwens"][0].update(idle_since=time.time()))
        return real(pane)
    monkeypatch.setattr(cli, "input_empty", send_stamps)
    _reap(m)
    assert not m.state()["qwens"][0].get("closed")
    assert not any(c.startswith("kill-pane") for c in m.tmux_calls())


# --- a box that cannot be read yet: a pane opened a second ago (the retro for 12-25) -------------

def _screens(monkeypatch, *texts):
    """The box reads as each of `texts` in turn (None: unreadable), the last one from then on.
    Returns the pauses taken; a pause passes at once."""
    left, naps = list(texts), []
    monkeypatch.setattr(cli, "BOX_WAIT_S", screen.BOX_WAIT_S)
    monkeypatch.setattr(screen, "input_text",
                        lambda pane: left.pop(0) if len(left) > 1 else left[0])
    # Whole seconds only: on a busy machine subprocess polls with the same time.sleep, in fractions.
    monkeypatch.setattr(screen.time, "sleep", lambda s: naps.append(s) if s >= 1 else None)
    return naps


def test_the_box_is_read_again_until_it_is_drawn(m, monkeypatch, capsys):
    naps = _screens(monkeypatch, None, None, "")
    screen._box_guard(1, "%1", False)
    assert len(naps) == 2 and "cannot be read yet" in capsys.readouterr().err


def test_a_box_never_drawn_is_refused_after_the_wait(m, monkeypatch, capsys):
    naps = _screens(monkeypatch, None)
    with pytest.raises(SystemExit):
        screen._box_guard(1, "%1", False)
    assert sum(naps) == screen.BOX_WAIT_S and "cannot be read" in capsys.readouterr().err


@pytest.mark.parametrize("age, waits", [(5, 115), (100, screen.BOX_WAIT_S),
                                        (9999, screen.BOX_WAIT_S)])
def test_a_pane_that_is_still_starting_gets_more_time(m, monkeypatch, capsys, age, waits):
    naps = _screens(monkeypatch, None)
    monkeypatch.setattr(screen, "_pane_started", lambda pane: time.time() - age)
    with pytest.raises(SystemExit):
        screen._box_guard(1, "%1", False)
    assert sum(naps) == waits and f"for up to {waits} s" in capsys.readouterr().err


def test_text_that_shows_up_while_waiting_is_not_pasted_over(m, monkeypatch, capsys):
    _screens(monkeypatch, None, "half a sentence")
    with pytest.raises(SystemExit):
        screen._box_guard(1, "%1", False)
    assert "half a sentence" in capsys.readouterr().err


def test_a_reply_that_starts_while_waiting_is_refused(m, monkeypatch, capsys):
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    _screens(monkeypatch, None, "")
    with pytest.raises(SystemExit):
        screen._box_guard(1, "%1", False)
    assert "busy" in capsys.readouterr().err


def test_a_readable_box_never_waits(m, monkeypatch):
    naps = _screens(monkeypatch, "")
    screen._box_guard(1, "%1", False)
    assert naps == []
