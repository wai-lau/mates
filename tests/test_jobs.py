"""A chat whose only background job is a wait loop that may never end (jobs.py), as `mates watch`
tells it. The retro for 2026-12-26: one looped for 2.5 hours after its job had finished."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import time

import pytest

import cli  # noqa: F401  (first: the command modules import it back)
import jobs
import loadguard
import watch
from ceo_world import _env, w  # noqa: F401  (fixtures)

UP, CHAT = 20000, 100
SHELL = "/bin/zsh\0-c\0source /home/x/.claude/shell-snapshots/s.sh && eval 'x'"


@pytest.fixture
def proc(tmp_path, monkeypatch):
    """add(pid, parent, name, age in s, CPU s, command line, session id): a fake /proc."""
    root = tmp_path / "proc"
    root.mkdir()
    (root / "uptime").write_text(f"{UP}.00 1.00\n")
    monkeypatch.setattr(loadguard, "PROC", root)

    def add(pid, parent, name, age, cpu=0, cmd="", sid=""):
        d = root / str(pid)
        d.mkdir(exist_ok=True)
        f = ["S", parent, *[0] * 9, 0, 0, int(cpu * jobs.HZ), 0, 0, 0, 0, 0, (UP - age) * jobs.HZ]
        (d / "stat").write_text(f"{pid} ({name}) " + " ".join(map(str, f)))
        (d / "cmdline").write_text(cmd)
        (d / "environ").write_text(f"A=1\0CLAUDE_CODE_SESSION_ID={sid}\0")
    add(1, 0, "init", UP)
    add(CHAT, 1, "claude", 9000, cpu=500)
    add(150, CHAT, "python3", 9000, cmd="mcp serve", sid="s")  # an MCP server of the chat
    add(200, CHAT, "zsh", 7200, cmd=SHELL, sid="s")
    add(201, 200, "sleep", 3, sid="s")
    return add


def test_a_sleep_loop_alone_is_found(proc):
    assert jobs.wait_loop(CHAT, "s") == {"pid": 200, "s": 7200}


def test_so_is_one_that_outlived_a_restart_of_the_chat(proc):
    proc(200, 1, "zsh", 7200, cmd=SHELL, sid="s")
    assert jobs.wait_loop(CHAT, "s") == {"pid": 200, "s": 7200}
    assert jobs.wait_loop(CHAT, "other") is None


@pytest.mark.parametrize("what", [
    (200, CHAT, "zsh", 1700, 0, SHELL),       # young
    (201, 200, "sleep", 7195),                # one long sleep: a timer
    (200, CHAT, "zsh", 7200, 100, SHELL),     # the loop does work of its own
    (202, 200, "python3", 7000),              # it runs something
    (300, CHAT, "zsh", 7000, 0, SHELL),       # another job beside it, no loop
    (400, 1, "simulate", 7000, 6000),         # a job started apart, still at work
])
def test_anything_else_is_left_alone(proc, what):
    proc(*what, *[""] * (6 - len(what)), sid="s") if len(what) > 5 else proc(*what, sid="s")
    assert jobs.wait_loop(CHAT, "s") is None


def test_a_process_apart_that_does_nothing_does_not_hide_it(proc):
    proc(400, 1, "helper", 7000, 1, sid="s")
    assert jobs.wait_loop(CHAT, "s")


def test_the_watch_tells_it_once(w, monkeypatch):
    asked = []
    monkeypatch.setattr(jobs, "wait_loop", lambda *a: asked.append(a) or {"pid": 7, "s": 7300})
    w.chat("alpha", status="shell", since=600)
    now, cache = time.time(), {}
    seen = watch._merged({}, watch.snapshot(now, cache))
    assert not asked  # it has worked in the last half hour
    w.chat("alpha", None, "shell", since=7200)
    snap = watch.snapshot(now, cache)
    (line,) = [x for _, x in watch.news(seen, snap, now)]
    assert "only waited in a sleep loop (process 7) for 2 h" in line
    assert watch.news(watch._merged(seen, snap), snap, now) == []
    watch.snapshot(now + 60, cache)
    assert len(asked) == 1  # not at every look
