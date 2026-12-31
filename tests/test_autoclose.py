"""The tab of a chat that nobody used for two hours is closed, and nothing is lost by it
(autoclose.py; owner rule, 2026-12-30)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

import cli  # first: the command modules import it back
import autoclose
import chats
import jobs
import launch
import leadwake
import loadguard
import session
import shrink
import watch
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_leadwake import DIALOG, IDLE, TYPING

H = 3600
NOW = time.time()


@pytest.fixture
def box(w, monkeypatch):
    """A chat in the repo app, idle for 2.5 hours, in a tab that is not on screen."""
    box = type("Box", (), {})()
    box.sent, box.screen, box.mode, box.shown = [], IDLE, "0", "@9"
    box.w, box.told, box.procs = w, [], {}

    def out(*args):
        if args[0] == "display-message":
            return {"#{pane_pid}": str(os.getppid()), "#{window_id}": "@1",
                    "#{pane_in_mode}": box.mode}.get(args[-1], f"{os.getppid()} main") + "\n"
        if args[0] == "capture-pane":
            return "\n".join(box.screen) + "\n"
        if args[0] == "list-clients":
            return box.shown + "\n"
        box.sent.append(args[-1])
        return ""

    def chat(folder="app", idle=2.5 * H, **kw):
        rec = w.chat(folder, since=idle, **{"tmux": "0:@1.%7", **kw})
        (w.src / folder / ".git").mkdir(exist_ok=True)
        return rec
    monkeypatch.setattr(cli, "_tmux_out", out)
    monkeypatch.setattr(autoclose, "_finisher", box.told.append)
    monkeypatch.setattr(loadguard, "PROC", Path("/proc"))
    monkeypatch.setattr(jobs, "_procs", lambda: {
        os.getpid(): (os.getppid(), "claude", 0, 0), os.getppid(): (1, "zsh", 0, 0), **box.procs})
    cli.LOG.parent.mkdir(parents=True, exist_ok=True)
    w.config("autoclose", "2\n")
    box.chat, box.app = chat, str(w.src / "app")
    return box


def test_an_idle_chat_ends_with_its_own_exit(box):
    rec = box.chat()
    assert autoclose.tick({}, NOW) == ["app"]
    assert box.sent == ["/exit", "Enter"] and box.told == [box.app]
    row = autoclose.closed()[box.app]
    assert row["session"] == rec["sessionId"] and row["tmux"] == "main" and row["pane"] == "%7"


@pytest.mark.parametrize("conf", [None, "off\n", "0\n", "3\n"])
def test_nothing_is_closed_when_off_or_not_yet_due(box, conf):
    box.chat()
    f = box.w.home / ".config" / "mates" / "autoclose"
    f.write_text(conf) if conf else f.unlink()
    assert autoclose.tick({}, NOW) == [] and box.sent == []


def _why(box, **kw):
    box.chat(**kw)
    assert autoclose.tick({}, NOW) == [] and box.sent == [] and autoclose.closed() == {}
    recs = chats.live()
    return autoclose.why_open(recs[0], recs, 2, NOW)


@pytest.mark.parametrize(("kw", "why"), [
    ({"idle": 1.9 * H}, "used 11"), ({"status": "busy"}, "working"),
    ({"status": "shell"}, "background job"), ({"status": "waiting"}, "asks something"),
    ({"status": "new word"}, "unknown"), ({"tmux": ""}, "no tab"),
])
def test_a_chat_in_use_stays_open(box, kw, why):
    assert why in _why(box, **kw)


@pytest.mark.parametrize(("state", "why"), [
    ({"shown": "@1"}, "on screen"), ({"mode": "1"}, "scrolled back"),
    ({"screen": TYPING}, "text in its input box"), ({"screen": DIALOG}, "question"),
])
def test_a_tab_in_use_stays_open(box, state, why):
    vars(box).update(state)
    assert why in _why(box)


def test_a_private_folder_stays_open_and_is_not_read(box, monkeypatch):
    box.w.config("private", box.app + "\n")
    monkeypatch.setattr(chats, "_end", lambda sid: pytest.fail("read"))
    assert "private" in _why(box)


def test_the_ceos_own_chat_is_never_closed(box):
    rec = box.chat()
    (box.w.src / ".git").mkdir()
    f = box.w.home / ".claude" / "sessions" / "app.json"
    f.write_text(json.dumps({**rec, "cwd": str(box.w.src)}))
    assert autoclose.tick({}, NOW) == [] and box.sent == []


def test_a_chat_that_mates_open_could_not_bring_back_stays(box):
    box.chat()
    (box.w.src / "app" / ".git").rmdir()
    recs = chats.live()
    assert "bring this" in autoclose.why_open(recs[0], recs, 2, NOW)
    (box.w.src / "app" / ".git").mkdir()
    assert autoclose.why_open(recs[0], recs, 2, NOW) is None
    assert "bring this" in autoclose.why_open(recs[0], recs * 2, 2, NOW)  # two chats in one folder


def test_an_open_qwen_pane_keeps_it(box):
    session.STATE_DIR.mkdir(parents=True, exist_ok=True)
    f = session.STATE_DIR / f"{session.repo_key(box.app)}.json"
    f.write_text(json.dumps({"root": box.app, "qwens": [{"n": 1, "closed": False}]}))
    assert "Qwen" in _why(box)
    f.write_text(json.dumps({"root": box.app, "qwens": [{"n": 1, "closed": True}]}))
    assert autoclose.tick({}, NOW) == ["app"]


def test_a_follower_at_work_keeps_it(box, monkeypatch):
    monkeypatch.setattr(autoclose.subagents, "running",
                        lambda now: {(session.repo_key(box.app), "app"): 1})
    assert "follower" in _why(box)


def test_the_shortening_by_mates_is_no_use_of_the_chat(box):
    rec = box.chat(idle=1.2 * H)  # the end of mates' own /compact, 50 minutes after the last use
    row = {"ts": int(NOW - 1.2 * H - 90), "folder": box.app, "session": rec["sessionId"]}
    log = cli.LOG.parent / "shrunk.jsonl"
    log.write_text(json.dumps(row) + "\n")
    assert autoclose.tick({}, NOW) == ["app"]
    autoclose.forget(box.app)
    log.write_text(json.dumps({**row, "ts": row["ts"] - 3 * H}) + "\n")  # used again since
    assert autoclose.tick({}, NOW) == []


def test_a_command_she_ran_in_it_is_use(box):
    box.chat()
    at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(NOW - 600))
    with open(chats.transcript(box.w.sid("app")), "a") as f:
        f.write(json.dumps({"type": "system", "uuid": "u", "timestamp": at,
                            "content": "<command-name>/add-dir</command-name>"}) + "\n")
    assert autoclose.tick({}, NOW) == []


def _timer(box, name, at, recurring, days=30):
    """The lines that CronCreate leaves in a transcript."""
    made = {"id": name, "recurring": recurring, "durable": False, "nextFireAt": at * 1000}
    made |= {"maxAgeMs": days * 86400_000} if recurring else {}
    with open(chats.transcript(box.w.sid("app")), "a") as f:
        f.write(json.dumps({"type": "user", "message": {"content": []}, "toolUseResult": made})
                + "\n")


def test_a_timer_in_the_chat_keeps_it_until_it_is_gone(box):
    box.chat()
    _timer(box, "daily", NOW - 2 * 86400, True)
    _timer(box, "past", NOW - 5 * H, False)
    mem = {}
    assert autoclose.tick(mem, NOW) == []
    recs = chats.live()
    assert "timer" in autoclose.why_open(recs[0], recs, 2, NOW)
    with open(chats.transcript(box.w.sid("app")), "a") as f:
        f.write(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "CronDelete", "input": {"id": "daily"}}]}}) + "\n")
    assert autoclose.tick(mem, NOW + 61) == ["app"]


def test_a_single_timer_ahead_keeps_it_and_a_past_one_does_not(box):
    box.chat()
    _timer(box, "once", NOW + 30, False)
    mem = {}
    assert autoclose.tick(mem, NOW) == []
    assert autoclose.tick(mem, NOW + 61) == ["app"]  # the same transcript, not read again


@pytest.mark.parametrize(("parent", "cpu", "line", "env", "stays"), [
    ("chat", 0, jobs.SNAPSHOT, b"", True),        # a shell that the chat started
    ("chat", 9e9, b"mcp-server", b"", False),     # its own helper, not a job
    (1, 9e9, b"sim", b"mine", True),              # left to itself, and at work
    (1, 0, b"server", b"mine", False),            # left to itself, and idle
    (1, 9e9, b"sim", b"", False),                 # another chat's
])
def test_a_job_of_the_chat_keeps_it(box, monkeypatch, parent, cpu, line, env, stays):
    rec = box.chat()
    box.procs[77] = (os.getpid() if parent == "chat" else 1, "x", 0, cpu)
    mine = f"CLAUDE_CODE_SESSION_ID={rec['sessionId']}".encode()
    read = {"cmdline": line, "environ": b"A=1\0" + mine if env else b"A=1"}
    monkeypatch.setattr(jobs, "_read", lambda pid, name: read[name])
    assert autoclose.tick({}, NOW) == ([] if stays else ["app"])


def test_a_chat_can_ask_to_stay_until_a_time(box, monkeypatch, capsys):
    box.chat()
    box.w.at("app", monkeypatch)
    assert _run(capsys, "stay", "--hours", "3", "the long copy runs")[0] == 0
    assert autoclose.tick({}, NOW) == []
    assert "the long copy runs" in _run(capsys, "autoclose")[1]
    assert autoclose.tick({}, NOW + 3 * H + 60) == ["app"]


def test_the_ceo_asks_for_another_chat_and_takes_it_back(box, monkeypatch, capsys):
    box.chat()
    monkeypatch.setenv("MATES_CEO", "1")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("MATES_ROOT", str(box.w.src))
    assert _run(capsys, "stay", "app", "--until", "23:59", "busy tonight")[0] == 0
    assert autoclose.tick({}, NOW) == []
    assert _run(capsys, "stay", "app", "--done")[0] == 0
    assert autoclose.tick({}, NOW) == ["app"]


@pytest.mark.parametrize("args", [
    ["app", "--hours", "3"], ["app", "--hours", "100", "why"], ["app", "--hours", "-1", "why"],
    ["app", "--until", "soon", "why"], ["app", "why"], ["--hours", "3", "why"],
    ["app", "--until", "2020-01-01 10:00", "why"],
])
def test_a_stay_needs_a_chat_a_reason_and_an_end_in_reach(box, capsys, args):
    box.chat()
    assert _run(capsys, "stay", *args)[0] == 2
    assert not autoclose._file("stay.json").exists()


def test_until_is_the_next_time_the_clock_says_so():
    at = time.mktime((2026, 12, 30, 22, 0, 0, 0, 0, -1))
    a = type("A", (), {"hours": None, "until": "05:30"})
    assert time.strftime("%d %H:%M", time.localtime(autoclose._until(a, at))) == "31 05:30"
    a.until = "22:30"
    assert time.strftime("%d %H:%M", time.localtime(autoclose._until(a, at))) == "30 22:30"


def test_words_typed_at_the_last_moment_keep_it(box, monkeypatch):
    box.chat()
    monkeypatch.setattr(leadwake, "type_into", lambda pane, text: False)
    assert autoclose.tick({}, NOW) == [] and autoclose.closed() == {} and box.told == []


def test_a_closed_chat_is_no_news_and_stays_in_the_overview(box, monkeypatch, capsys):
    box.chat()
    box.w.doc("app", "# x\n\n## Open\n\n**APP-1. Which?**\n")
    seen = watch.snapshot(NOW, {})
    autoclose.tick({}, NOW)
    box.w.end("app")
    monkeypatch.setenv("MATES_CEO", "1")
    monkeypatch.setattr(cli, "_claude_pid", lambda: 42)
    clock = [NOW]

    class Quiet(Exception):
        """Ten minutes without news."""

    def sleep(s):
        clock[0] += s
        if clock[0] > NOW + 600:
            raise Quiet
    monkeypatch.setattr(watch, "_own_work", lambda now: {})
    watch._save_seen(seen)
    with monkeypatch.context() as m, pytest.raises(Quiet):
        m.setattr(watch, "time", types.SimpleNamespace(sleep=sleep, time=lambda: clock[0]))
        watch.watch([])
    assert "ended" not in capsys.readouterr().out
    monkeypatch.delenv("MATES_CEO")
    out = _run(capsys, "chats")[1]
    assert "app, last used" in out and "closed by mates" in out and "APP-1 (Open)" in out


def test_a_start_brings_that_very_conversation_back(box):
    rec = box.chat()
    autoclose.tick({}, NOW)
    st = {"claude_title": "mates app", "claude_session": "another"}
    assert launch._claude_plan(st, box.app, True, []) == ["--resume", rec["sessionId"]]
    assert autoclose.closed() == {} and st["claude_session"] == rec["sessionId"]


def test_a_fresh_start_forgets_it(box):
    box.chat()
    autoclose.tick({}, NOW)
    st = {"claude_title": "mates app", "claude_session": None}
    assert launch._claude_plan(st, box.app, False, [])[0] == "--session-id"
    assert autoclose.closed() == {}


def test_a_chat_started_without_mates_is_no_longer_closed(box):
    rec = box.chat()
    autoclose.tick({}, NOW)
    autoclose._change("autoclosed.json", lambda d: d[box.app].update(pid=rec["pid"] + 1))
    box.chat(idle=60)
    autoclose.tick({}, NOW + 61)
    assert autoclose.closed() == {}


def test_an_alert_opens_the_closed_chat_first(box, monkeypatch, capsys):
    box.chat()
    autoclose.tick({}, NOW)
    box.w.end("app")
    started = []

    def start(path, tab):
        started.append((str(path), tab))
        box.chat(idle=1)
    monkeypatch.setattr(chats, "start", start)
    monkeypatch.setattr(session, "find_lead", lambda root: "%7" if started else None)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    assert _run(capsys, "wake", "app", "disk full", "--from", "lag-watch")[0] == 0
    assert started == [(box.app, "main")]
    assert "[mates wake from lag-watch] disk full" in box.sent


@pytest.fixture
def ending(box, monkeypatch):
    """A chat that was told to end; `box.pane` is what its pane shows, None once that is gone."""
    box.chat()
    autoclose.tick({}, NOW)
    box.p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    start = Path(f"/proc/{box.p.pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    shell = os.getppid()
    autoclose._change("autoclosed.json", lambda d: d[box.app].update(
        pid=box.p.pid, procStart=start, shell=shell))
    box.sent.clear()
    box.pane, box.calls = f"{shell} zsh", []

    def out(*args):
        if args[0] == "display-message":
            if box.pane is None:
                raise RuntimeError("no such pane")
            return box.pane + "\n"
        box.calls.append(args)
        return ""
    monkeypatch.setattr(cli, "_tmux_out", out)
    monkeypatch.setattr(jobs, "_procs", lambda: dict(box.procs))
    monkeypatch.setattr(autoclose.layout, "_tmux", lambda *a: type("R", (), {"stdout": ""}))
    monkeypatch.setattr(autoclose, "_wait", lambda done, s: done())
    yield box
    box.p.kill()
    box.p.wait()


def test_the_empty_shell_it_leaves_is_closed(ending):
    ending.p.kill()
    ending.p.wait()
    assert autoclose.finish(ending.app) == 0
    assert ending.calls == [("kill-pane", "-t", "%7")]
    assert json.loads((cli.LOG.parent / "autoclosed.jsonl").read_text())["folder"] == ending.app


@pytest.mark.parametrize(("clients", "saved"), [("", True), ("/dev/pts/1\n", False)])
def test_the_layout_is_saved_when_nobody_is_attached(ending, monkeypatch, tmp_path, clients, saved):
    script, ran = tmp_path / "save.sh", []
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)

    def tmux(*a):
        ran.append(a)
        out = {"show-option": f"{script}\n", "list-clients": clients}.get(a[0], "")
        return type("R", (), {"stdout": out})
    monkeypatch.setattr(autoclose.layout, "_tmux", tmux)
    ending.p.kill()
    ending.p.wait()
    assert autoclose.finish(ending.app) == 0
    assert (("run-shell", "-b", f"{script} quiet") in ran) is saved


@pytest.mark.parametrize("pane", [None, "1 zsh", f"{os.getppid()} vim", "child"])
def test_only_that_empty_shell_is_closed(ending, pane):
    ending.p.kill()
    ending.p.wait()
    if pane == "child":  # the shell runs something else of hers
        ending.procs = {5: (os.getppid(), "make", 0, 0)}
    else:
        ending.pane = pane
    assert autoclose.finish(ending.app) == 0 and ending.calls == []


def test_a_chat_that_does_not_end_is_left_alone(ending, monkeypatch):
    assert autoclose.finish(ending.app) == 1
    assert ending.calls == [("send-keys", "-t", "%7", "Escape")] and autoclose.closed() == {}
    monkeypatch.setattr(autoclose, "why_open", lambda *a: None)
    monkeypatch.setattr(autoclose, "_close", lambda rec, now: True)
    assert autoclose.tick({}, time.time() + H) == []
    assert autoclose.tick({}, time.time() + 7 * H) == ["app"]


def test_the_switch(box, capsys):
    box.chat()
    assert _run(capsys, "autoclose", "off")[1].startswith("Off") and autoclose.hours() is None
    assert "app: may be closed now" in _run(capsys, "autoclose", "on")[1]
    assert autoclose.hours() == 2 and autoclose.tick({}, NOW) == ["app"]
    assert "closed" in _run(capsys, "autoclose", "on", "--hours", "4")[1] and autoclose.hours() == 4
    assert _run(capsys, "autoclose", "on", "--hours", "0")[0] == 2


def test_the_shortening_itself_is_unchanged():
    assert shrink.IDLE_S == 50 * 60
