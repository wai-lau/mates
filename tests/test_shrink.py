"""A big chat is shortened just before Claude's cache of it runs out, and only when nobody is
using it (shrink.py; owner rule, 2026-12-27)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import os
import time
from pathlib import Path

import pytest

import cli  # first: the command modules import it back
import chats
import leadprice
import loadguard
import shrink
from ceo_world import _env, w  # noqa: F401  (fixtures)
from test_leadwake import DIALOG, IDLE, TYPING

NOW = time.time()


def _iso(at):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(at))


def _reply(w, folder, at, tokens):
    p = w.say(folder, "Done.")
    lines = p.read_text().splitlines()
    d = json.loads(lines[-1])
    d["timestamp"] = _iso(at)
    d["message"] |= {"model": "claude-opus-5-6", "usage": {"cache_read_input_tokens": tokens}}
    p.write_text("\n".join([*lines[:-1], json.dumps(d)]) + "\n")
    return p


@pytest.fixture
def box(w, monkeypatch):
    """A chat of 300k tokens, idle for 51 minutes, in a tmux pane; `sent` holds what is typed."""
    box = type("Box", (), {})()
    box.sent, box.screen, box.mode, box.pid, box.clients = [], IDLE, "0", os.getppid(), ""

    def out(*args):
        if args[0] == "display-message":
            return f"{box.mode if 'mode' in args[-1] else box.pid}\n"
        if args[0] == "capture-pane":
            return "\n".join(box.screen) + "\n"
        if args[0] == "list-clients":
            return box.clients
        box.sent.append(args[-1])
        return ""

    def chat(folder="app", idle=51 * 60, tokens=300_000, **kw):
        w.chat(folder, None, since=kw.pop("since", idle), tmux="0:@1.%7", **kw)
        return _reply(w, folder, NOW - idle, tokens)
    monkeypatch.setattr(cli, "_tmux_out", out)
    monkeypatch.setattr(loadguard, "PROC", Path("/proc"))
    cli.LOG.parent.mkdir(parents=True, exist_ok=True)
    box.chat = chat
    return box


def test_a_big_idle_chat_is_shortened_once(box):
    box.chat()
    mem = {}
    assert shrink.tick(mem, NOW) == ["app"]
    assert box.sent == [shrink.ASK, "Enter"] and shrink.ASK.startswith("/compact [mates")
    assert "\n" not in shrink.ASK
    assert shrink.tick(mem, NOW + 61) == [] and len(box.sent) == 2
    assert json.loads((cli.LOG.parent / "shrunk.jsonl").read_text())["folder"].endswith("app")


@pytest.mark.parametrize("kw", [
    {"tokens": 240_000}, {"idle": 48 * 60}, {"idle": 58 * 60}, {"idle": 3 * 3600},
    {"status": "busy"}, {"status": "waiting"},
    {"since": 60},  # she did something there a minute ago that got no reply
])
def test_any_other_chat_is_left_alone(box, kw):
    box.chat(**kw)
    assert shrink.tick({}, NOW) == [] and box.sent == []


def test_a_chat_that_only_waits_for_its_job_is_shortened_too(box):
    box.chat(status="shell")
    assert shrink.tick({}, NOW) == ["app"] and "each job still running" in box.sent[0]


def test_a_private_chat_is_not_even_read(box, w, monkeypatch):
    box.chat()
    d = w.home / ".config" / "mates"
    d.mkdir(parents=True, exist_ok=True)
    (d / "private").write_text(f"{w.src}/app\n")
    monkeypatch.setattr(chats, "_end", lambda sid: pytest.fail("read"))
    assert shrink.tick({}, NOW) == [] and box.sent == []


@pytest.mark.parametrize("state", [
    {"screen": TYPING}, {"screen": DIALOG}, {"mode": "1"},
    {"clients": f"{int(NOW) - 60} %7\n"},  # she is at that pane
    {"pid": 1 << 30},  # another tmux server's pane has that number here
])
def test_a_pane_in_use_is_left_alone_and_tried_again(box, state):
    box.chat()
    before = {k: getattr(box, k) for k in state}
    vars(box).update(state)
    mem = {}
    assert shrink.tick(mem, NOW) == [] and box.sent == []
    vars(box).update(before)
    assert shrink.tick(mem, NOW + 30) == []  # a look a minute
    assert shrink.tick(mem, NOW + 61) == ["app"]


def test_her_being_at_another_pane_or_long_ago_does_not_hold_it(box):
    box.chat()
    box.clients = f"{int(NOW) - 5} %8\n{int(NOW) - 900} %7\n"
    assert shrink.tick({}, NOW) == ["app"]


def test_a_chat_already_shortened_is_as_long_as_its_summary(box):
    p = box.chat()
    with open(p, "a") as f:
        f.write(json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": _iso(NOW),
                            "compactMetadata": {"postTokens": 60_000}}) + "\n")
    size = leadprice.next_message(p.read_text().splitlines(), NOW)
    assert size["tokens"] == 60_000 and size["until"] <= NOW  # no cache holds the summary yet
    assert shrink.tick({}, NOW) == [] and box.sent == []
