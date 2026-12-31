"""`mates send` and `mates answer`: what a send pastes and when it refuses."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import time

import cli
import panes
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, IDLE_FOOTER, SPIN_FOOTER, _capture, _q, _used_screen
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


def test_send_pastes_prefixed_message(m):
    m.send("fix add() in a.txt", "--continue")
    calls = [c for c in m.tmux_calls() if c.split()[0] in ("load-buffer", "paste-buffer", "send-keys")]
    assert calls == ["load-buffer -b mates-1 -", "paste-buffer -p -d -b mates-1 -t %1", "send-keys -t %1 Enter"]
    assert m.buffers() == ["[from Claude] fix add() in a.txt\n" + cli.ASK_SUFFIX.format(worktree=m.wt)]
    # OpenCode's write tool takes an absolute path, and Qwen once made `.mates/question.md`
    # into /mates/question.md (spire 11-12), so the footer names the full path.
    assert f" {m.wt}/.mates/question.md " in m.buffers()[0]
    t = m.task()
    assert (t["summary"], t["reason"], t["files"], t["attempts"]) == ("fix add() in a.txt", "clear check", ["a.txt"], 1)
    assert t["base"] == m.git("rev-parse", "HEAD") and not t["direct"]


def test_send_refuses_dirty_worktree(m):
    (m.wt / "a.txt").write_text("qwen's unmerged work\n")
    (m.wt / "new.py").write_text("x = 1\n")
    code, _, err = m.run("send", 1, "--reason", "r", "next task")
    assert code != 0 and "merge 1" in err and "discard 1" in err and "a.txt" in err
    assert (m.wt / "a.txt").read_text() == "qwen's unmerged work\n" and (m.wt / "new.py").exists()
    assert m.buffers() == [] and m.task() is None


def test_send_refuses_busy(m):
    m.ses("ses_1")
    m.msg("ses_1", "user", time.time())  # a message with no reply yet
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "busy" in err and m.buffers() == []


def test_send_refuses_second_open_task(m):
    session.ensure_worktree(m.root, 2)
    st = m.state()
    st["qwens"].append(_q(str(m.root), 2, task={"id": "other", "direct": False}))
    session.save(str(m.root), st)
    m.pane("%2", 2)
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "pane 2" in err and "parallel" in err and m.buffers() == []


def test_send_refuses_shell_pane(m):
    m.live(False)  # qwen is not running in the pane (the wrapper's shell, or OpenCode quit)
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and cli.QWEN_LIVE in err and m.buffers() == []


def test_send_refuses_nonempty_input(m):
    m.input("┃  half a sentence Wai is typ\n")
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "input box" in err and m.buffers() == []


def test_send_refusal_prints_the_box_text_and_the_way_out(m):
    """owner rule, 2026-11-17: if the Qwen input box has text, read it, then either use or delete it; do
    not hold up prompts for Qwen."""
    _capture(m, _used_screen(["  ┃", "  ┃  half a sentence\x1b[2K Wai is typ", "  ┃"], IDLE_FOOTER))
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "half a sentence?[2K Wai is typ" in err and "\x1b" not in err
    assert "--clear-box" in err and m.buffers() == []
    assert not any(c.startswith("send-keys") for c in m.tmux_calls())


def test_send_refusal_cuts_long_box_text(m):
    _capture(m, _used_screen(["  ┃"] + ["  ┃  " + "x" * 50] * 60 + ["  ┃"], IDLE_FOOTER))
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and 1500 < err.count("x") <= 2000


def test_send_clear_box_deletes_the_text_then_pastes(m):
    _capture(m, _used_screen(["  ┃", "  ┃  half a sentence", "  ┃"], IDLE_FOOTER))
    # the stub's send-keys hook: once BSpace keys arrive, the box reads empty
    (m.t / "on-any").write_text(
        f"#!/bin/sh\ngrep -q BSpace '{m.t}/tmux.log' && "
        f"cp '{m.t}/empty' '{m.t}/capture'\nexit 0\n")
    (m.t / "on-any").chmod(0o755)
    (m.t / "empty").write_text(_used_screen(EMPTY_BOX, IDLE_FOOTER))
    code, _, err = m.run("send", 1, "--reason", "r", "--clear-box", "task")
    assert code == 0, err
    calls = m.tmux_calls()
    keys = [c for c in calls if c.startswith("send-keys") and "BSpace" in c]
    assert keys and sum(c.count("BSpace") for c in keys) >= len("half a sentence") + 10
    assert m.buffers()[-1].startswith("[from Claude] task")
    assert calls.index(keys[0]) < calls.index("load-buffer -b mates-1 -")


def test_send_clear_box_refuses_when_the_text_stays(m):
    _capture(m, _used_screen(["  ┃", "  ┃  half a sentence", "  ┃"], IDLE_FOOTER))  # the stub never deletes anything
    code, _, err = m.run("send", 1, "--reason", "r", "--clear-box", "task")
    assert code != 0 and "still" in err and m.buffers() == []


def test_send_clear_box_leaves_a_busy_pane_alone(m):
    _capture(m, _used_screen(["  ┃", "  ┃  half a sentence", "  ┃"], SPIN_FOOTER))
    code, _, err = m.run("send", 1, "--reason", "r", "--clear-box", "task")
    assert code != 0 and "busy" in err
    assert not any(c.startswith("send-keys") for c in m.tmux_calls())


def test_answer_refuses_with_text_and_clears_with_flag(m):
    m.send()
    _capture(m, _used_screen(["  ┃", "  ┃  half a sentence", "  ┃"], IDLE_FOOTER))
    code, _, err = m.run("answer", 1, "yes")
    assert code != 0 and "half a sentence" in err and "--clear-box" in err
    n = len(m.buffers())
    code, _, err = m.run("answer", 1, "--clear-box", "yes")
    assert code != 0 and "still" in err and len(m.buffers()) == n
    assert any(c.startswith("send-keys") and "BSpace" in c for c in m.tmux_calls())


def test_input_text_reads_the_box(m):
    _capture(m, _used_screen(["  ┃", "  ┃  line one", "  ┃  line two", "  ┃"], IDLE_FOOTER))
    assert cli.input_text("%1") == "line one\nline two"
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    assert cli.input_text("%1") == ""
    m.input('┃  Ask anything… "Fix a TODO"\n')
    assert cli.input_text("%1") == ""
    m.input("n\nn\ne\nc\n")
    assert cli.input_text("%1") is None


def test_send_refuses_a_too_narrow_pane(m):
    """A 1-column pane (human-music, 2026-11-16: `mates add` squeezed by panes mates does not
    own) cannot draw OpenCode; send must say the pane is too narrow, not that Wai is typing."""
    (m.t / "pane-width").write_text("1 30\n")
    m.input("n\nn\ne\nc\n")  # what OpenCode draws at width 1: no readable input box
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "1 columns wide" in err and "input box" not in err and m.buffers() == []
    (m.t / "pane-width").write_text("60 30\n")
    m.input("┃  Ask anything… \"Fix a TODO in the codebase\"\n")
    assert m.run("send", 1, "--reason", "r", "task")[0] == 0


def _narrow_beside_lead(m, lead_cols):
    """Qwen pane %1 is 30 columns wide right of the lead %0 in a 120-column window; a resize of
    the lead gives the pane its columns back (the fake tmux then reports 60)."""
    m.lead_pane()
    (m.t / "widths").write_text(f"%0 0 {lead_cols} 120 0 40\n%1 {lead_cols + 1} 30 120 0 40\n")
    (m.t / "pane-width").write_text("30 40\n")
    hook = m.t / "on-any"
    hook.write_text(f"#!/bin/sh\ntail -1 '{m.t}/tmux.log' | grep -q '^resize-pane -t %0 -x' && "
                    f"echo '60 40' > '{m.t}/pane-width'\nexit 0\n")
    hook.chmod(0o755)
    m.input("┃  Ask anything… \"Fix a TODO in the codebase\"\n")


def test_send_widens_a_narrow_pane_instead_of_refusing(m):
    _narrow_beside_lead(m, 89)
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code == 0, err
    assert "resize-pane -t %0 -x 79" in m.tmux_calls()  # 10 columns from the lead


def test_send_refuses_a_narrow_pane_when_the_window_has_no_room(m):
    _narrow_beside_lead(m, 40)  # the lead is already a third of the window: it gives nothing
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "30 columns wide" in err and "no room" in err and m.buffers() == []
    assert not any(c.startswith("resize-pane") for c in m.tmux_calls())


def test_send_refuses_a_too_short_pane(m):
    """A stacked pane squeezed to a few rows cannot draw OpenCode either: say so."""
    (m.t / "pane-width").write_text("100 5\n")
    m.input("┃  Ask anything… \"Fix a TODO in the codebase\"\n")
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "5 rows tall" in err and "mates remove" in err and m.buffers() == []
    (m.t / "pane-width").write_text("100 12\n")
    assert m.run("send", 1, "--reason", "r", "task")[0] == 0


def test_send_refuses_missing_pane(m):
    m.no_panes()
    m.lead_pane()
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "gone" in err
    assert m.state()["qwens"][0]["closed"] is True and m.buffers() == []


def test_send_refuses_failed_pane(m):
    m.no_panes()
    m.pane("%1", 1, failed=True)
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "failed" in err and m.buffers() == []
    assert m.state()["qwens"][0]["closed"] is False


def test_send_rebases_clean_worktree(m):
    head = m.lead_commit("b.txt", "lead moved on\n")
    m.send()
    assert m.git("rev-parse", "HEAD", cwd=m.wt) == head
    assert m.git("rev-parse", "refs/heads/mates/qwen-1") == head
    assert (m.wt / "b.txt").read_text() == "lead moved on\n"
    assert m.task()["base"] == head
    assert cli.worktree_dirty(str(m.root), 1) == []


def test_send_starts_new_session(m):
    m.ses("ses_old", updated_s=time.time() - 100)
    m.on_enter_creates_session("ses_new")
    m.send()
    bufs = m.buffers()
    assert bufs[0] == "/new" and bufs[1].startswith("[from Claude] ")
    assert m.task()["opencode_session"] == "ses_new"
    assert m.state()["qwens"][0]["opencode_session"] == "ses_new"


def test_send_continue_keeps_session(m):
    m.ses("ses_old", updated_s=time.time() - 100)
    m.on_enter_creates_session("ses_new")
    m.send("more on that", "--continue")
    assert [b for b in m.buffers() if b == "/new"] == []
    assert m.task()["opencode_session"] == "ses_old"


def test_wait_finds_late_session_row(m):
    m.send()
    assert m.task()["opencode_session"] is None  # no row yet
    code, out, _ = m.run("wait", 1, "--timeout", "0.2")
    assert (code, out) == (1, "timeout\n")  # busy while the session is unknown
    now = time.time() + 1
    m.ses("ses_late", updated_s=now)
    m.msg("ses_late", "user", now)
    m.msg("ses_late", "assistant", now + 1, completed_s=now + 2, finish="stop")
    code, out, _ = m.run("wait", 1, "--timeout", "5")
    assert out == "idle\n"
    assert m.task()["opencode_session"] == "ses_late"


def test_send_reminds_after_two_attempts(m):
    _, err = m.send()
    assert "attempt" not in err
    _, err = m.send("fix a.txt, and this time keep the test")  # nothing changed: the same task, again
    assert "attempt 2" in err and "discard 1" in err
    assert m.task()["attempts"] == 2
    assert [r["outcome"] for r in m.log()] == ["sent-back"]


def test_a_file_in_the_checks_brackets_is_not_called_missing(m, capsys):
    (m.root / "there.py").write_text("x = 1\n")
    m.git("add", "there.py")
    m.git("commit", "-qm", "a file")
    cmd = '[ $(wc -l < there.py) -le 500 ] && (python3 "there.py"; python3 gone.py)'
    panes.warn_missing_check_files(str(m.root), "HEAD", cmd)
    err = capsys.readouterr().err
    assert err.count("the check names") == 1 and "names gone.py," in err
