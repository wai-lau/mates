"""The load guard, turbo mode and phone notifications."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import json
import os
import time

import pytest

import cli
import loadguard
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import _checked_and_diffed, _idle_since, _lead_window, _old_chat, _q, _reap
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


# --- turbo mode (owner rule, 2026-11-24: move all workloads out of Qwen into Claude subagents during this
# time): the last hours before the weekly reset, under the pace line.

def test_send_refuses_in_turbo_mode(m, monkeypatch):
    monkeypatch.setattr(cli.delegate.usage, "read", lambda *a, **k: {"on": True, "endgame": True, "to_reset": 7200})
    code, _, err = m.run("send", 1, "--reason", "r", "--files", "a.txt", "fix a.txt")
    assert code != 0 and "turbo mode" in err and "Claude subagent" in err and m.task() is None


def test_send_works_past_the_endgame_pace_line(m, monkeypatch):
    monkeypatch.setattr(cli.delegate.usage, "read", lambda *a, **k: {"on": False, "endgame": True, "to_reset": 7200})
    m.send()
    assert m.task() is not None


# --- phone notifications (Wai, 2026-11-24: yes to wiring mates to her ntfy server) ---------------

def test_a_finished_task_notifies_through_notify(m, monkeypatch, tmp_path):
    bin_ = tmp_path / "nbin"
    bin_.mkdir()
    log = tmp_path / "notify.log"
    (bin_ / "notify").write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> {log}\n")
    (bin_ / "notify").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.delenv("MATES_NO_NOTIFY")
    cli._notify("/x/repo", 1, "question", "which file?")
    for _ in range(50):
        if log.exists():
            break
        time.sleep(0.05)
    args = log.read_text().splitlines()
    assert args[:6] == ["-c", "mates", "-p", "default", "-t", "repo: Qwen pane 1 question"] and args[6] == "which file?"


def test_notify_is_silent_when_off_or_missing(m, monkeypatch):
    monkeypatch.setattr(cli.delegate.shutil, "which", lambda name: None)
    cli._notify("/x/repo", 1, "done", "ok")  # no notify installed: nothing happens, nothing raises
    monkeypatch.setattr(cli.delegate.shutil, "which", lambda name: "/bin/false")
    cli._notify("/x/repo", 1, "idle")  # not a word that notifies


# --- the load guard (owner rule, 2026-11-29: avoid Qwen when system load is high) and the model unload

def _set_pressure(m, avg60):
    loadguard.PSI_CPU.write_text(f"some avg10=0.00 avg60={avg60:.2f} avg300=40.00 total=1\n")


def test_send_refuses_while_cpu_pressure_is_high(m):
    _set_pressure(m, 75.0)
    code, _, err = m.run("send", 1, "--reason", "r", "do it")
    assert code != 0 and "75.0" in err and "Claude follower" in err
    assert m.buffers() == [] and m.task() is None


def test_send_goes_when_cpu_pressure_is_low(m):
    _set_pressure(m, 3.0)
    code, _, err = m.run("send", 1, "--reason", "r", "do it")
    assert code == 0, err
    assert m.task() is not None


def test_send_despite_load_goes_and_is_logged(m):
    _set_pressure(m, 75.0)
    code, _, err = m.run("send", 1, "--reason", "r", "--despite-load", "do it")
    assert code == 0, err
    assert "75.0" in err and "--despite-load" in err and m.task() is not None
    rows = [json.loads(l) for l in cli.LOG.read_text().splitlines()]
    (row,) = [r for r in rows if r.get("event") == "despite-load"]
    assert row["summary"] == "despite-load send"  # the lead forced it: no standing permission named


def test_send_falls_back_to_loadavg_when_psi_is_unreadable(m, monkeypatch):
    loadguard.PSI_CPU.unlink()
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    loadguard.LOADAVG.write_text("3.70 1.00 1.00 1/1 1\n")  # over 0.9 * 4
    code, _, err = m.run("send", 1, "--reason", "r", "do it")
    assert code != 0 and "3.70" in err and m.task() is None
    loadguard.LOADAVG.write_text("3.50 1.00 1.00 1/1 1\n")
    assert m.run("send", 1, "--reason", "r", "do it")[0] == 0


def test_answer_refuses_while_cpu_pressure_is_high(m):
    m.send()
    _set_pressure(m, 75.0)
    code, _, err = m.run("answer", 1, "go on")
    assert code != 0 and "75.0" in err
    assert m.run("answer", 1, "--despite-load", "go on")[0] == 0


def test_add_refuses_while_cpu_pressure_is_high(m):
    _lead_window(m, "%2", ["%0 0 100 200 0 50", "%1 101 99 200 0 50"])
    _set_pressure(m, 75.0)
    code, _, err = m.run("add")
    assert code != 0 and "75.0" in err and "mates add --despite-load" in err
    assert not any(c.startswith("split-window") for c in m.tmux_calls())
    _set_pressure(m, 3.0)
    assert m.run("add")[0] == 0


def test_a_pane_skipped_at_launch_says_why(m):
    st = m.state()
    st["qwens"][0].update(closed=True, closed_load=True)
    session.save(str(m.root), st)
    code, _, err = m.run("send", 1, "--reason", "r", "do it")
    assert code != 0 and "no room for Qwen at launch" in err and "mates add" in err


@pytest.fixture
def unloads(monkeypatch):
    calls = []
    monkeypatch.setattr(loadguard, "unload_model", lambda *a, **k: calls.append(1) or "unloaded the Qwen model")
    return calls


def test_discard_unloads_the_model_when_no_other_pane_has_a_task(m, unloads):
    m.send()
    code, out, err = m.run("discard", 1, "--share", "0")
    assert code == 0, err
    assert unloads == [1] and "unloaded the Qwen model" in out


def test_discard_keeps_the_model_while_another_pane_has_a_task(m, unloads):
    m.send()
    session.ensure_worktree(m.root, 2)
    st = m.state()
    st["qwens"].append(_q(str(m.root), 2, task={"id": "other", "direct": False}))
    session.save(str(m.root), st)
    code, _, err = m.run("discard", 1, "--share", "0")
    assert code == 0, err
    assert unloads == []


def test_discard_succeeds_when_the_unload_fails(m, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("ollama is gone")
    monkeypatch.setattr(loadguard, "unload_model", boom)
    m.send()
    code, out, err = m.run("discard", 1, "--share", "0")
    assert code == 0, err
    assert "discarded Qwen pane 1" in out and "could not unload" in err and m.task() is None


def test_reap_unloads_after_closing_an_idle_pane(m, unloads):
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    _reap(m)
    assert "kill-pane -t %1" in m.tmux_calls() and unloads == [1]


def test_reap_leaves_the_model_when_nothing_closed(m, unloads):
    _idle_since(m, 300)
    _old_chat(m, 1900)
    _reap(m)
    assert unloads == []


def test_remove_unloads_the_model_when_no_other_pane_has_a_task(m, unloads):
    code, out, err = m.run("remove", 1)
    assert code == 0, err
    assert unloads == [1]


def test_remove_keeps_the_model_while_another_pane_has_a_task(m, unloads):
    session.ensure_worktree(m.root, 2)
    st = m.state()
    st["qwens"].append(_q(str(m.root), 2, task={"id": "other", "direct": False}))
    session.save(str(m.root), st)
    code, _, err = m.run("remove", 1)
    assert code == 0, err
    assert unloads == []


def test_merge_unloads_the_model_when_no_other_pane_has_a_task(m, unloads):
    m.send("make a.txt say b")
    _checked_and_diffed(m)
    code, out, err = m.run("merge", 1)
    assert code == 0, err
    assert unloads == [1] and "unloaded the Qwen model" in out


# --- repos that run Qwen whenever they need (owner decision, 2026-12-13) -------------------------

def _qwen_always(m, monkeypatch, tmp_path, listed):
    f = tmp_path / "qwen-always"
    f.write_text(f"# repos\n{m.root}\n" if listed else "# repos\n/some/other/repo\n")
    monkeypatch.setattr(loadguard, "QWEN_ALWAYS", f)


def test_listed_repo_sends_past_the_load_guard(m, monkeypatch, tmp_path):
    _qwen_always(m, monkeypatch, tmp_path, listed=True)
    _set_pressure(m, 75.0)
    code, _, err = m.run("send", 1, "--reason", "r", "do it")
    assert code == 0, err
    assert "whenever it needs" in err and m.task() is not None
    rows = [json.loads(l) for l in cli.LOG.read_text().splitlines()]
    (row,) = [r for r in rows if r.get("event") == "despite-load"]  # still logged
    assert "at any time" in row["summary"] and "75.0" in row["reason"]  # not a lead's override


def test_unlisted_repo_is_still_refused(m, monkeypatch, tmp_path):
    _qwen_always(m, monkeypatch, tmp_path, listed=False)
    _set_pressure(m, 75.0)
    code, _, err = m.run("send", 1, "--reason", "r", "do it")
    assert code != 0 and m.task() is None


def test_listed_repo_sends_past_claude_first(m, monkeypatch, tmp_path):
    import usage
    monkeypatch.setattr(usage, "read", lambda *a, **k: {"on": True, "claude_first": True,
                                                        "endgame": False, "left": 33.3})
    _qwen_always(m, monkeypatch, tmp_path, listed=False)
    code, _, err = m.run("send", 1, "--reason", "r", "do it")
    assert code != 0 and "Claude first" in err
    _qwen_always(m, monkeypatch, tmp_path, listed=True)
    code, _, err = m.run("send", 1, "--reason", "r", "do it")
    assert code == 0, err


def test_a_refusal_soon_after_an_unload_names_it_and_the_wait(m, monkeypatch, tmp_path):
    monkeypatch.setattr(loadguard, "UNLOADED", tmp_path / "u.json")
    monkeypatch.setattr(loadguard, "load_refusal", lambda *a, **k: "Windows has only 900 MB")
    loadguard.note_unload()
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "unloaded Qwen 0 min ago" in err and "mates send --wait-room" in err


def test_wait_room_sends_once_there_is_room(m, monkeypatch):
    calls = []
    monkeypatch.setattr(loadguard, "wait_room", lambda *a, **k: calls.append(1))
    monkeypatch.setattr(loadguard, "load_refusal", lambda *a, **k: "Windows has only 900 MB")
    code, _, err = m.run("send", 1, "--reason", "r", "--wait-room", "task")
    assert code == 0, err
    assert calls == [1] and "waiting for lasting room" in err


def test_wait_room_refuses_when_room_never_lasts(m, monkeypatch):
    monkeypatch.setattr(loadguard, "wait_room", lambda *a, **k: "Windows has only 900 MB")
    code, _, err = m.run("answer", 1, "--purpose", "p", "--wait-room", "hello")
    assert code != 0 and "no lasting room" in err and m.buffers() == []


def test_wait_room_keeps_the_pane_from_idle_closing(m, monkeypatch):
    stamps = []

    def wait_room(*a, tick=None, **k):
        tick()
        stamps.append(m.state()["qwens"][0]["idle_since"])
    monkeypatch.setattr(loadguard, "wait_room", wait_room)
    t0 = time.time()
    code, _, err = m.run("answer", 1, "--purpose", "p", "--wait-room", "hello")
    assert code == 0, err
    assert stamps and stamps[0] >= t0


def test_wait_room_and_despite_load_do_not_go_together(m):
    code, _, err = m.run("send", 1, "--reason", "r", "--wait-room", "--despite-load", "task")
    assert code != 0 and "not allowed with" in err and m.task() is None


def test_a_listed_repo_does_not_wait_for_room(m, monkeypatch, tmp_path):
    _qwen_always(m, monkeypatch, tmp_path, listed=True)
    monkeypatch.setattr(loadguard, "wait_room", lambda *a, **k: pytest.fail("waited"))
    code, _, err = m.run("send", 1, "--reason", "r", "--wait-room", "task")
    assert code == 0, err
    assert "waiting" not in err and m.task() is not None


def test_a_listed_repo_waits_for_room_after_an_unload(m, monkeypatch, tmp_path):
    # owner decision, 2026-12-22: a repo that runs Qwen whenever it needs also waits out the
    # hold-off after a low-memory unload, for lasting room, then sends
    _qwen_always(m, monkeypatch, tmp_path, listed=True)
    monkeypatch.setattr(loadguard, "UNLOADED", tmp_path / "u.json")
    loadguard.note_unload()
    calls = []
    monkeypatch.setattr(loadguard, "wait_room", lambda *a, **k: calls.append(1))
    code, _, err = m.run("answer", 1, "--purpose", "p", "hello")
    assert code == 0, err
    assert calls == [1] and "unloaded Qwen" in err and "waiting for lasting room" in err


def test_a_listed_repo_goes_ahead_when_room_never_lasts_after_an_unload(m, monkeypatch, tmp_path):
    _qwen_always(m, monkeypatch, tmp_path, listed=True)
    monkeypatch.setattr(loadguard, "UNLOADED", tmp_path / "u.json")
    loadguard.note_unload()
    monkeypatch.setattr(loadguard, "wait_room", lambda *a, **k: "Windows has only 900 MB")
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code == 0, err
    assert "going ahead" in err and m.task() is not None


def test_a_listed_repo_does_not_wait_long_after_an_unload(m, monkeypatch, tmp_path):
    _qwen_always(m, monkeypatch, tmp_path, listed=True)
    monkeypatch.setattr(loadguard, "UNLOADED", tmp_path / "u.json")
    loadguard.note_unload(now=time.time() - loadguard.HOLD_OFF_S - 60)
    monkeypatch.setattr(loadguard, "wait_room", lambda *a, **k: pytest.fail("waited"))
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code == 0, err
