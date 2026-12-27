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
GREP = 'until grep -q "all done" run.log; do sleep 60; done'


def shell(cmd):
    """The command line of the shell that Claude Code starts for a background command."""
    cmd = cmd.replace("'", "'\"'\"'")
    return ("/bin/zsh\0-c\0source /home/x/.claude/shell-snapshots/s.sh && { 'eval' 'while :; do a; "
            f"done'; }} && eval '{cmd}' < /dev/null && pwd -P >| /tmp/claude-1-cwd")


SHELL = shell(GREP)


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
    assert jobs.wait_loop(CHAT, "s") == {"pid": 200, "s": 7200, "cmd": GREP}


def test_so_is_one_that_outlived_a_restart_of_the_chat(proc):
    proc(200, 1, "zsh", 7200, cmd=SHELL, sid="s")
    assert jobs.wait_loop(CHAT, "s")["pid"] == 200
    assert jobs.wait_loop(CHAT, "other") is None


@pytest.mark.parametrize("what", [
    (200, CHAT, "zsh", 3500, 0, SHELL),       # young
    (201, 200, "sleep", 7195),                # one long sleep: a timer
    (200, CHAT, "zsh", 7200, 100, SHELL),     # the loop does work of its own
    (202, 200, "python3", 7000),              # it runs something
    (300, CHAT, "zsh", 7000, 0, SHELL),       # another job beside it, no loop
    (400, 1, "simulate", 7000, 6000),         # a job started apart, still at work
])
def test_anything_else_is_left_alone(proc, what):
    proc(*what, *[""] * (6 - len(what)), sid="s") if len(what) > 5 else proc(*what, sid="s")
    assert jobs.wait_loop(CHAT, "s") is None


@pytest.mark.parametrize("cmd", [
    "end=$(date -d '10:45' +%s); until grep -q x log; do [ $(date +%s) -ge $end ] && exit; "
    "sleep 30\ndone; tail log",
    'until [ "$(date +%H%M)" -ge 0531 ]; do sleep 60; done; for f in *; do cat $f; done',
    "for i in $(seq 1 700); do grep -q ' done:' log && break; sleep 10; done",
    "while ! test -s out; do n=$((n+1)); [ $n = 90 ] && break; sleep 20; done",
    "while [ ! -f a.done ] && systemctl --user is-active --quiet sweep; do sleep 60; done",
    "while kill -0 4155 2>/dev/null; do sleep 20; done",
    "while pgrep -x rsync; do sleep 20; done",
])
def test_a_loop_with_an_end_of_its_own_is_left_alone(proc, cmd):
    proc(200, CHAT, "zsh", 7200, cmd=shell(cmd), sid="s")
    assert jobs.wait_loop(CHAT, "s") is None


@pytest.mark.parametrize(("cmd", "shown"), [
    (f"date +%s; {GREP}; date +%s", GREP),  # the end has to be the loop's
    ("while pgrep -f 'go test'; do sleep 5; done", None),  # it can find itself
    ("while kill -0 7; do sleep 5; done\n" + GREP, GREP),
    ("bash wait.sh", None),  # no loop to be seen
])
def test_a_loop_without_one_is_named_with_what_it_runs(proc, cmd, shown):
    proc(200, CHAT, "zsh", 7200, cmd=shell(cmd), sid="s")
    assert jobs.wait_loop(CHAT, "s")["cmd"] == (shown or cmd)


@pytest.mark.parametrize(("limit", "found"), [
    ("", True), ("[ $(date +%s) -ge $end ] && exit; ", False)])
def test_the_loop_may_be_in_a_script(proc, tmp_path, limit, found):
    (tmp_path / "wait.sh").write_text(f"until test -s out; do {limit}sleep 30\ndone\n")
    proc(200, CHAT, "zsh", 7200, cmd=shell("bash wait.sh"), sid="s")
    proc(201, 200, "bash", 7200, cmd="bash\0wait.sh\0", sid="s")
    (loadguard.PROC / "201" / "cwd").symlink_to(tmp_path)
    proc(202, 201, "sleep", 3, sid="s")
    got = jobs.wait_loop(CHAT, "s")
    assert (got and got["cmd"]) == ("until test -s out; do sleep 30 done" if found else None)


def test_of_two_loops_the_one_without_an_end_is_named(proc):
    proc(200, CHAT, "zsh", 7200, cmd=shell("while kill -0 7; do sleep 5; done"), sid="s")
    proc(300, CHAT, "zsh", 5000, cmd=SHELL, sid="s")
    proc(301, 300, "sleep", 3, sid="s")
    assert jobs.wait_loop(CHAT, "s") == {"pid": 300, "s": 5000, "cmd": GREP}


def test_a_process_apart_that_does_nothing_does_not_hide_it(proc):
    proc(400, 1, "helper", 7000, 1, sid="s")
    assert jobs.wait_loop(CHAT, "s")


def test_the_watch_tells_it_once(w, monkeypatch):
    asked = []
    monkeypatch.setattr(jobs, "wait_loop", lambda *a: (
        asked.append(a) or {"pid": 7, "s": 7300, "cmd": GREP}))
    w.chat("alpha", status="shell", since=600)
    now, cache = time.time(), {}
    seen = watch._merged({}, watch.snapshot(now, cache))
    assert not asked  # it has worked in the last hour
    w.chat("alpha", None, "shell", since=7200)
    snap = watch.snapshot(now, cache)
    (line,) = [x for _, x in watch.news(seen, snap, now)]
    assert "only waited in a sleep loop without a time limit (process 7) for 2 h" in line
    assert line.endswith(f"It runs: {GREP}")
    assert watch.news(watch._merged(seen, snap), snap, now) == []
    watch.snapshot(now + 60, cache)
    assert len(asked) == 1  # not at every look
