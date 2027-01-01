"""`mates open` and Claude Code's dialog at the resume of a big old conversation (chats.py): it
takes the summary, the choice that Claude Code has marked, so that the chat can be messaged."""

# ruff: noqa: F811, RUF001  (fixtures are taken by name; Claude Code's own mark)
import datetime
import json
import os
import socket
import subprocess
import time
import types

import pytest

import cli  # first: the command modules import it back
import ceo
import chats
import layout
import leadwake
import resumed
import session
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)

DIALOG = """\
  still open: the last words of the chat

──────────────────────────────────────────────────────────────────────────────────
  This session is 17h 54m old and 352.9k tokens.

  Resuming the full session uses a lot of your usage limits. Resuming from a
  summary uses less.

  ❯ 1. Resume from summary (instant, recommended)
    2. Resume full session as-is
    3. Don't ask again

  enter to confirm · n to cancel
"""
MOVED = DIALOG.replace("❯ 1.", "  1.").replace("  2. Resume", "❯ 2. Resume")
QUOTED = "● It showed:\n    ❯ 1. Resume from summary (instant, recommended)\n    2. Resume full " \
         "session as-is\n" + "─" * 60 + "\n ❯ 1. Yes, run it\n   2. No\n"
ASKING = {"status": "waiting", "waitingFor": "dialog open", "tmux": "main:@7.%7"}


@pytest.fixture
def pane(w, monkeypatch, private_dir):
    """alpha's chat comes up in pane %7 of window @7 and stands at a dialog. `p.screen` is what the
    pane shows, `p.shown_at` the second from which it does, `p.keys` what was typed. Enter on the
    dialog lets the chat go on, idle, 3 s later. The clock runs only while mates sleeps."""
    (w.src / "alpha").mkdir()
    p = types.SimpleNamespace(screen=DIALOG, shown_at=0, keys=[], calls=[], clients="", clock=0.0,
                              after={"status": "idle", "waitingFor": None}, done=None)
    start, sock = time.time(), socket.socket(socket.AF_UNIX)
    sock.bind(str(private_dir / "s"))
    p.up = {"name": "mates alpha", "messagingSocketPath": str(private_dir / "s"), **ASKING}

    def sleep(s):
        p.clock += s
        if p.done is not None and p.clock >= p.done:
            w.chat("alpha", **{**p.up, **p.after})

    def tmux(*args):
        p.calls.append(args)
        out = "7\n" if args[0] == "new-window" else "main\n" if args[0] == "display" else ""
        if args[0] == "new-window":
            w.chat("alpha", **p.up)
        if args[0] == "list-clients":
            out = p.clients
        if args[0] == "capture-pane":
            assert "%7" in args
            out = p.screen if p.clock >= p.shown_at else ""
        if args[0] == "display-message":
            asks = args[-1]
            out = {"#{pane_pid}": str(os.getpid()), "#{pane_in_mode}": "0",
                   "#{window_id}": "@7"}.get(asks, "") + "\n"
        if args[0] == "send-keys":
            assert "%7" in args
            p.keys.append(args[-1])
            if p.done is None and args[-1] == "Enter":
                p.done = p.clock + 3
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(chats, "time", types.SimpleNamespace(
        time=lambda: start + p.clock, sleep=sleep, strftime=time.strftime,
        localtime=time.localtime))
    monkeypatch.setattr(layout, "_tmux", tmux)
    monkeypatch.setattr(cli, "_tmux_out", lambda *a: tmux(*a).stdout)
    monkeypatch.setenv("TMUX_PANE", "%1")
    return p


def test_the_summary_is_taken_and_the_chat_can_be_messaged(pane, capsys):
    rc, out, err = _run(capsys, "open", "alpha")
    assert rc == 0 and pane.keys == ["Enter"], out + err
    assert "opened 'mates alpha'" in out and "from its summary" in out and "WAITING" not in out


def test_a_dialog_that_is_drawn_a_moment_later_is_answered_too(pane, capsys):
    pane.shown_at = 2
    assert _run(capsys, "open", "alpha")[0] == 0 and pane.keys == ["Enter"]


@pytest.mark.parametrize("screen", [MOVED, QUOTED, DIALOG.replace("Resume full", "Keep the"),
                                    " Do you trust this folder?\n ❯ 1. Yes\n   2. No\n"])
def test_any_other_question_is_left_to_her(pane, capsys, screen):
    pane.screen = screen
    rc, out, _ = _run(capsys, "open", "alpha")
    assert rc == 1 and not pane.keys and "WAITING FOR WAI in its pane (dialog open)" in out
    assert "from its summary" not in out and pane.clock < 30


def test_enter_is_pressed_once_and_a_next_question_is_told(pane, capsys):
    pane.after = {}  # it still asks: another dialog came
    rc, out, _ = _run(capsys, "open", "alpha")
    assert rc == 1 and pane.keys == ["Enter"] and "WAITING FOR WAI" in out


def test_a_question_of_a_running_chat_is_no_reason_to_open_it(pane, w, capsys):
    w.chat("alpha", **pane.up)
    pane.screen = QUOTED
    rc, _, err = _run(capsys, "open", "alpha")
    assert rc == 2 and "already has a chat" in err and not pane.keys


def test_a_private_chats_screen_is_not_read(pane, w, capsys):
    d = w.home / ".config" / "mates"
    d.mkdir(parents=True, exist_ok=True)
    (d / "private").write_text(f"{w.src / 'alpha'}\n")
    assert _run(capsys, "open", "alpha")[0] == 1
    assert not pane.keys and "capture-pane" not in [c[0] for c in pane.calls]


def test_open_answers_it_in_a_chat_that_already_stands_there(pane, w, capsys):
    w.chat("alpha", **pane.up)
    rc, out, err = _run(capsys, "open", "alpha")
    assert rc == 0 and pane.keys == ["Enter"] and "from its summary" in out, err
    assert "new-window" not in [c[0] for c in pane.calls]


def test_a_chat_whose_tab_is_on_screen_is_left_to_her(pane, w, capsys):
    w.chat("alpha", **pane.up)
    pane.clients = "@7\n"
    rc, _, err = _run(capsys, "open", "alpha")
    assert rc == 2 and "already has a chat" in err and not pane.keys


def test_a_running_chat_with_no_dialog_is_refused_as_before(pane, w, capsys):
    w.chat("alpha", **{**pane.up, "status": "idle", "waitingFor": None})
    rc, _, err = _run(capsys, "open", "alpha")
    assert rc == 2 and "already has a chat" in err and not pane.keys


# --- `mates resumed`: after a start of the computer, with nobody at the keyboard


@pytest.fixture
def boot(pane, monkeypatch):
    monkeypatch.setattr(resumed, "time", chats.time)  # the same clock
    monkeypatch.setattr(ceo, "up_s", lambda: 320 + pane.clock - resumed.LOOK_S)
    pane.woke = []
    monkeypatch.setattr(leadwake, "wake", lambda *a: pane.woke.append(a) or True)
    return pane


def test_after_a_boot_every_chat_is_helped_the_one_on_screen_too(boot, w, capsys):
    w.chat("alpha", **boot.up)
    boot.clients = "@7\n"
    rc, out, err = _run(capsys, "resumed")
    assert rc == 0 and boot.keys == ["Enter"] and "alpha: resumed from its summary" in out, err


def test_after_a_boot_the_envoys_own_chat_is_helped(boot, w, capsys):
    w.chat(".", **boot.up)
    boot.after = {}  # the fake would bring up alpha
    assert _run(capsys, "resumed")[0] == 0 and boot.keys == ["Enter"]


def test_after_a_boot_a_chat_that_comes_up_later_is_helped(boot, w, capsys):
    boot.done, boot.after = 60, {}  # alpha comes up after a minute, at the dialog
    assert _run(capsys, "resumed")[0] == 0 and boot.keys == ["Enter"] and boot.clock > 60


@pytest.mark.parametrize("screen", [MOVED, QUOTED, " Do you trust this folder?\n ❯ 1. Yes\n"])
def test_after_a_boot_any_other_question_is_left_to_her(boot, w, capsys, screen):
    w.chat("alpha", **boot.up)
    boot.screen = screen
    rc, out, _ = _run(capsys, "resumed")
    assert rc == 0 and not boot.keys and "0 of 1 chats" in out
    assert boot.clock < resumed.LOOK_S + 10


def test_after_a_boot_enter_is_pressed_once_a_chat(boot, w, capsys):
    w.chat("alpha", **boot.up)
    boot.after = {}  # the dialog stays
    assert _run(capsys, "resumed")[0] == 0 and boot.keys == ["Enter"]


def _envoy(boot, w, *rows):
    """The Envoy's chat stands idle; its transcript ends with `rows` of (type, seconds ago)."""
    sid = "1" * 36
    w.chat(".", **{**boot.up, "status": "idle", "waitingFor": None, "sessionId": sid})
    p = session.PROJECTS_DIR / "x" / f"{sid}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    now = chats.time.time() + resumed.LOOK_S
    p.write_text("cut row}\n" + "".join(json.dumps({"type": kind, "timestamp": datetime.datetime
        .fromtimestamp(now - ago, datetime.UTC).isoformat()}) + "\n" for kind, ago in rows))


def test_after_a_boot_the_silent_envoy_gets_its_first_message(boot, w, capsys):
    _envoy(boot, w, ("assistant", 4000), ("user", 100))
    _, out, _ = _run(capsys, "resumed")
    assert boot.woke == [(chats.src(), ceo.BOOT)] and "typed it" in out


def test_after_a_boot_an_envoy_that_has_answered_gets_nothing(boot, w, capsys):
    _envoy(boot, w, ("assistant", 4000), ("assistant", 200))
    assert _run(capsys, "resumed")[0] == 0 and not boot.woke


def test_long_after_a_boot_nothing_is_typed(boot, w, capsys, monkeypatch):
    _envoy(boot, w, ("assistant", 99999))
    monkeypatch.setattr(ceo, "up_s", lambda: ceo.BOOT_S + 1)
    assert _run(capsys, "resumed")[0] == 0 and not boot.woke


def test_no_other_chat_gets_the_first_message(boot, w, capsys):
    w.chat("alpha", **{**boot.up, "status": "idle", "waitingFor": None})
    assert _run(capsys, "resumed")[0] == 0 and not boot.woke
