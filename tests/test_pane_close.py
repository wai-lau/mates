"""Closing unused Qwen panes and reaping them."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import json
import os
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


@pytest.mark.parametrize("what", ["card", "chats"])
def test_one_watcher_on_the_machine_looks_at_the_card_and_the_idle_chats(m, monkeypatch, what):
    """Every repo has a watcher, but there is one display card and one set of chats: the others
    leave them alone, and take over when the one that looks is gone."""
    import fcntl

    import reaper
    import shrink
    looks = []
    if what == "card":
        monkeypatch.setattr(cli.loadguard, "refit_if_squeezed", lambda: looks.append(1))
    else:
        monkeypatch.setattr(shrink, "tick", lambda mem, now: looks.append(1) or [])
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


@pytest.mark.parametrize("does, event", [
    ("refit_if_squeezed", "refit"), ("unload_if_windows_short", "windows-unload")])
def test_the_watcher_logs_each_unload(m, monkeypatch, does, event):
    """A refit left no trace: on 2026-12-31 a loaded model was gone and nothing said why."""
    noted = []
    monkeypatch.setattr(cli.loadguard, "note_unload", lambda: noted.append(1))
    monkeypatch.setattr(cli.loadguard, "refit_if_squeezed", lambda: None)
    monkeypatch.setattr(cli.loadguard, does, lambda *a: "down to 350 MiB")
    m.lead_pane()
    _count_reap_cycles(m, monkeypatch)
    assert m.run("reap", "--watch")[0] == 0
    row = m.log()[-1]
    assert (row["event"], row["reason"]) == (event, "down to 350 MiB")
    assert bool(noted) is (event == "windows-unload")  # only that one holds Qwen off afterwards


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


# --- a watcher replaces itself when mates' code changes (by hand before, 2026-12-18)

def _code(tmp_path, ok=True):
    here = tmp_path / "code"
    here.mkdir()
    (here / "cli.py").write_text("def main(): pass\n" if ok else "raise SystemExit(1)\n")
    (here / "reaper.py").write_text("def reap(): pass\n")
    return here


def test_a_watcher_restarts_on_settled_new_code(tmp_path, monkeypatch):
    import reaper
    monkeypatch.setattr(reaper.sys, "argv", ["/x/mates/cli.py", "reap", "--watch"])
    here, execs = _code(tmp_path), []
    seen = reaper.code_stamp(here)
    exe = lambda path, argv: execs.append(argv)  # noqa: E731
    assert reaper.restart_on_new_code(seen, here, seen + 99, exe) == seen and execs == []
    os.utime(here / "cli.py", (seen + 5, seen + 5))
    # settling
    assert reaper.restart_on_new_code(seen, here, seen + 20, exe) == seen and execs == []
    assert reaper.restart_on_new_code(seen, here, seen + 40, exe) == seen + 5
    assert execs == [[reaper.sys.executable, "/x/mates/cli.py", "reap", "--watch"]]


def test_a_watcher_keeps_running_when_the_new_code_does_not_import(tmp_path, monkeypatch, capsys):
    import reaper
    monkeypatch.setattr(reaper.sys, "argv", ["/x/mates/cli.py", "reap", "--watch"])
    here, execs = _code(tmp_path, ok=False), []
    stamp = reaper.code_stamp(here)
    assert reaper.restart_on_new_code(stamp - 1, here, stamp + 40,
                                      lambda *a: execs.append(a)) == stamp
    assert execs == [] and "does not import" in capsys.readouterr().err


def test_a_watcher_refuses_new_code_with_an_empty_file(tmp_path, monkeypatch, capsys):
    import reaper
    monkeypatch.setattr(reaper.sys, "argv", ["/x/mates/cli.py", "reap", "--watch"])
    here, execs = _code(tmp_path), []
    (here / "cli.py").write_text("")  # a crash left it 0 bytes: it still imports
    stamp = reaper.code_stamp(here)
    assert reaper.restart_on_new_code(stamp - 1, here, stamp + 40,
                                      lambda *a: execs.append(a)) == stamp
    assert execs == [] and "cli.py is empty" in capsys.readouterr().err


def test_a_watcher_refuses_new_code_without_its_entry_points(tmp_path, monkeypatch, capsys):
    import reaper
    monkeypatch.setattr(reaper.sys, "argv", ["/x/mates/cli.py", "reap", "--watch"])
    here, execs = _code(tmp_path), []
    (here / "reaper.py").write_text("x = 1\n")
    stamp = reaper.code_stamp(here)
    assert reaper.restart_on_new_code(stamp - 1, here, stamp + 40,
                                      lambda *a: execs.append(a)) == stamp
    assert execs == [] and "does not import" in capsys.readouterr().err


def test_a_failed_restart_keeps_the_watcher_and_retries(tmp_path, monkeypatch, capsys):
    import reaper
    monkeypatch.setattr(reaper.sys, "argv", ["/x/mates/cli.py", "reap", "--watch"])
    here = _code(tmp_path)
    stamp = reaper.code_stamp(here)

    def execv(*a):
        raise OSError("exec failed")
    assert reaper.restart_on_new_code(stamp - 1, here, stamp + 40, execv) == stamp - 1
    assert "cannot restart" in capsys.readouterr().err


def test_code_stamp_skips_a_file_gone_between_glob_and_stat(tmp_path, monkeypatch):
    import reaper
    here = _code(tmp_path)
    real = reaper.Path.stat

    def stat(self, *a, **k):
        if self.name == "cli.py":
            raise FileNotFoundError(self)
        return real(self, *a, **k)
    monkeypatch.setattr(reaper.Path, "stat", stat)
    assert reaper.code_stamp(here) == real(here / "reaper.py").st_mtime


def test_a_watcher_run_in_process_never_replaces_itself(tmp_path, monkeypatch):
    import reaper
    monkeypatch.setattr(reaper.sys, "argv", ["pytest"])
    here, execs = _code(tmp_path), []
    stamp = reaper.code_stamp(here)
    assert reaper.restart_on_new_code(stamp - 1, here, stamp + 40,
                                      lambda *a: execs.append(a)) == stamp - 1
    assert execs == []


def test_a_windows_unload_row_names_the_pane_in_use(m):
    import reaper
    st = m.state()
    st["qwens"][0]["chat_ts"] = time.time() - 60
    session.save(str(m.root), st)
    reaper._log_unload("/elsewhere", "windows-unload", "Windows short of memory",
                       "Windows had under 4096 MB free for 5 minutes")
    row = m.log()[-1]
    assert row["repo"] == str(m.root) and row["pane"] == 1 and row["cut_off"] is False
    assert row["panes_in_use"] == [f"{m.root.name}:1"]


def test_the_unload_row_skips_the_hand_entry_and_names_the_newest_pane(m, monkeypatch, tmp_path):
    import reaper
    other = {"root": "/r/other", "qwens": [
        {"n": 4, "hand": True, "chat_ts": time.time() - 10},
        {"n": 2, "task": {"paste_ts": time.time() - 30}}]}
    (session.STATE_DIR / "other.json").write_text(json.dumps(other))
    st = m.state()
    st["qwens"][0]["chat_ts"] = time.time() - 600
    session.save(str(m.root), st)
    assert reaper._panes_in_use() == [("/r/other", 2), (str(m.root), 1)]
