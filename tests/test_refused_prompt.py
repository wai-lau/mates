"""A permission prompt that Claude Code refuses by itself after two minutes waits for nobody: `mates
chats` says so, and the watch tells of it only when it stands longer than that."""

# ruff: noqa: F811, RUF001  (fixtures are taken by name; Claude Code's own marks)
import os
import time

import pytest

import cli
import watch
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)

PROMPT = """\
  an earlier line of the chat
╭─────────────────────────────────────────────────────────╮
 │ ahead if you can't tell what it does.
 ⚠ Claude Code will automatically block
 │ this request in 0:46, to avoid
 holding up an unattended session
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
PLAIN = PROMPT.replace("automatically block", "ask about")


@pytest.fixture
def asks(w, monkeypatch):
    """A chat that asks something in pane %7: asks(seconds since, what the screen shows)."""
    def put(since, screen=PROMPT, **kw):
        def tmux(*args):
            if screen is None:
                raise RuntimeError("no such pane")
            shown.append(args[0])
            return screen if args[0] == "capture-pane" else f"{os.getpid()}\n"

        shown.clear()
        monkeypatch.setattr(cli, "_tmux_out", tmux)
        w.chat("alpha", None, **{"status": "waiting", "since": since, "tmux": "main:@7.%7",
                                 "waitingFor": "permission prompt", **kw})
        now = time.time()
        found = watch.news({}, watch.snapshot(now, {}), now)
        return [urgent for urgent, line in found if "WAITING FOR WAI" in line]

    shown = put.shown = []
    return put


def test_it_is_news_only_when_it_outlives_its_own_end(asks):
    assert asks(90) == [] and asks(170) == []
    assert asks(190) == [True]


@pytest.mark.parametrize("screen", [PLAIN, "", None])
def test_any_other_prompt_is_news_after_a_minute(asks, screen):
    assert asks(30, screen) == [] and asks(90, screen) == [True]


def test_a_chat_outside_tmux_is_told_as_before(asks):
    assert asks(90, tmux=None) == [True]


def test_the_overview_says_how_long_it_has_left(asks, capsys):
    asks(90)
    out = _run(capsys, "chats")[1]
    assert "refuses by itself in 0:46" in out and "WAITING FOR WAI" not in out
    asks(90, PLAIN)
    out = _run(capsys, "chats")[1]
    assert "WAITING FOR WAI in its pane (permission prompt)" in out and "by itself" not in out


def test_the_screen_of_a_private_folder_or_a_working_chat_is_not_read(w, asks, capsys):
    asks(90, status="busy")
    _run(capsys, "chats")
    assert asks.shown == []
    w.config("private", str(w.src / "alpha"))
    assert asks(90) == [True] and asks.shown == []
