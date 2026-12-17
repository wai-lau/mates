"""Closing unused Qwen panes and reaping them."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import time

import pytest

import cli
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, SPIN_FOOTER, _capture, _checked_and_diffed, _idle_since, _lead_window, _old_chat, _reap, _used_screen
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


def test_reap_closes_a_pane_unused_for_10_minutes(m):
    assert cli.IDLE_CLOSE_S == 600
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    out = _reap(m)
    assert "kill-pane -t %1" in m.tmux_calls()
    q = m.state()["qwens"][0]
    assert q["closed"] is True and q["task"] is None
    assert "Qwen pane 1" in out and m.wt.exists()  # the worktree stays, as after a Wai close


def test_reap_keeps_a_recent_chat(m):
    _idle_since(m, 1900)
    _old_chat(m, 300)  # Wai talked to Qwen 5 minutes ago
    _reap(m)
    assert "kill-pane -t %1" not in m.tmux_calls() and m.state()["qwens"][0]["closed"] is False


def test_reap_keeps_a_task_that_ended_recently(m):
    _idle_since(m, 300)  # the last task was merged or discarded 5 minutes ago
    _old_chat(m, 1900)
    _reap(m)
    assert "kill-pane -t %1" not in m.tmux_calls()


def test_reap_keeps_a_pane_with_an_open_task(m):
    m.send()
    _idle_since(m, 7200)
    _old_chat(m, 7200)
    _reap(m)
    assert "kill-pane -t %1" not in m.tmux_calls() and m.task() is not None


def test_reap_keeps_a_pane_with_typed_text(m):
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    m.input("┃  half a message from Wai\n")
    _reap(m)
    assert "kill-pane -t %1" not in m.tmux_calls()


def test_reap_keeps_a_busy_pane(m):
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    _reap(m)
    assert "kill-pane -t %1" not in m.tmux_calls()


def test_reap_starts_the_clock_on_an_entry_without_one(m):
    """An entry saved before this rule has no idle_since: the first reap starts its clock
    rather than closing a pane it knows nothing about."""
    _old_chat(m, 7200)
    _reap(m)
    assert "kill-pane -t %1" not in m.tmux_calls()
    assert time.time() - m.state()["qwens"][0]["idle_since"] < 60


def test_task_end_starts_the_clock(m):
    """merge and discard both start it; so does `mates add` for a new pane."""
    m.send()
    code, out, err = m.run("discard", 1, "--share", "0")
    assert code == 0, err
    assert time.time() - m.state()["qwens"][0]["idle_since"] < 60


def test_send_to_a_reaped_pane_says_how_to_reopen(m):
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    _reap(m)
    code, out, err = m.run("send", 1, "--reason", "clear check", "fix a.txt")
    assert code != 0 and "unused" in err and "mates add" in err


def test_reap_logs_the_close(m):
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    _reap(m)
    assert [(r.get("event"), r.get("n")) for r in m.log()] == [("idle-close", 1)]


def _count_reap_cycles(m, monkeypatch, end_lead=True):
    """Wrap cli.reap so each cycle `reap --watch` runs is counted; the first one takes the lead
    pane away, as closing the window does, so a watcher that ignores its lock ends instead of
    looping for minutes."""
    cycles = []
    real = cli.reap

    def counted(args):
        cycles.append(1)
        code = real(args)
        if end_lead:
            m.no_panes()
        return code
    monkeypatch.setattr(cli, "reap", counted)
    monkeypatch.setattr(cli, "REAP_POLL_S", 0.01)
    return cycles


def test_reap_watch_runs_a_cycle_and_ends_with_the_lead(m, monkeypatch):
    """`mates reap --watch` (started by launch) runs reap every REAP_POLL_S and ends when
    the repo's lead pane is gone, so it never outlives the mates session."""
    m.lead_pane()
    assert m.state()["qwens"][0].get("idle_since") is None
    cycles = _count_reap_cycles(m, monkeypatch)
    code, out, err = m.run("reap", "--watch")
    assert code == 0, err
    assert len(cycles) == 1  # one real cycle ran before the lead went
    assert any(c.startswith("list-panes") for c in m.tmux_calls())
    assert m.state()["qwens"][0]["idle_since"] is not None  # and it started the pane's idle clock


# --- reap follow-ups (lead review of the Qwen version): launch starts the watcher, a merge
# and `mates add` restart the 30-minute clock, add clears the idle mark, and the close is
# logged as a pane event, not as an accepted Qwen task.

@pytest.mark.real_reaper
def test_launch_starts_the_reap_watcher(m, monkeypatch):
    started = []

    class FakePopen:
        def __init__(self, argv, **kw):
            started.append((argv, kw))
    monkeypatch.setattr(cli.subprocess, "Popen", FakePopen)
    cli.start_reaper(str(m.root))
    ((argv, kw),) = started
    assert argv[-2:] == ["reap", "--watch"]
    assert kw["env"]["MATES_LEAD"] == "1" and kw["env"]["MATES_ROOT"] == str(m.root)
    assert kw.get("start_new_session") is True


def test_one_reap_watcher_per_repo(m, monkeypatch):
    import fcntl
    m.lead_pane()
    cycles = _count_reap_cycles(m, monkeypatch)
    lock = cli.reaper_lock(str(m.root))
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        code, out, err = m.run("reap", "--watch")  # the lead pane is live: only the lock ends it
        assert code == 0, err
        assert cycles == []  # it left without running a cycle
    cycles = _count_reap_cycles(m, monkeypatch)
    m.lead_pane()
    assert m.run("reap", "--watch")[0] == 0 and len(cycles) == 1  # no lock held: it does run


def test_one_watcher_on_the_machine_looks_at_the_card(m, monkeypatch):
    """Every repo has a watcher, but there is one display card: the others leave it alone, and
    take over when the one that looks is gone."""
    import fcntl

    import reaper
    looks = []
    monkeypatch.setattr(cli.loadguard, "refit_if_squeezed", lambda: looks.append(1))
    lock = reaper.refit_lock()
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        m.lead_pane()
        _count_reap_cycles(m, monkeypatch)
        assert m.run("reap", "--watch")[0] == 0 and looks == []
    m.lead_pane()
    _count_reap_cycles(m, monkeypatch)
    assert m.run("reap", "--watch")[0] == 0 and looks


def test_merge_restarts_the_idle_clock(m):
    m.send()
    _checked_and_diffed(m)
    t0 = time.time()
    assert m.run("merge", 1)[0] == 0
    assert m.state()["qwens"][0]["idle_since"] >= t0


def test_add_restarts_the_idle_clock_and_clears_the_mark(m):
    st = m.state()
    st["qwens"][0].update(closed=True, closed_idle=True, idle_since=1.0)
    session.save(str(m.root), st)
    m.no_panes()
    _lead_window(m, "%6", ["%0 0 100 200 0 50", "%6 101 99 200 0 50"])
    t0 = time.time()
    assert m.run("add")[0] == 0
    q = m.state()["qwens"][0]
    assert q["closed"] is False and not q.get("closed_idle") and q["idle_since"] >= t0


def test_idle_close_is_logged_as_a_pane_event(m):
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    _reap(m)
    (rec,) = m.log()
    assert (rec["route"], rec["outcome"]) == ("pane", "closed") and rec["task_id"]
