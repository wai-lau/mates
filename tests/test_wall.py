"""`mates wall-say` types a text from the wall's keyboard into the CEO's chat: only into its empty
input line, never into a dialog, never as keys. It says apart what was typed but not confirmed."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import io
import json
import os
import re
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

import cli  # first: the command modules import it back
import away
import loadguard
import wall
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_leadwake import BUSY, DIALOG, RULE

FOOTER = "  4093▐CEO▌high-opus"


class Pane:
    """Claude Code's screen in a tmux pane, as far as the command sees it: `at` holds what happens
    right after so many looks at it, or after the paste (0)."""
    def __init__(self, world):
        self.w, self.box, self.buf, self.mode, self.looks = world, "", "", "0", 0
        self.dialog, self.at, self.did, self.eats, self.width = False, {}, [], False, 60
        self.kind, self.last_rows, self.moves = "user", 99, 0

    def cursor(self):
        return "3.40.0.0" if self.dialog else f"{2 + len(self.box)}.59.1.{self.mode}"

    def screen(self):
        if self.dialog:
            return DIALOG
        # behind a command's first letters Claude Code shows how it goes on
        box = self.box + ("x" if re.search(r"(^|\s)/\w+$", self.box) else "")
        rows = [line[i:i + self.width] for line in box.split("\n")
                for i in range(0, len(line) or 1, self.width)]
        rows = rows[-self.last_rows:]
        return ["● Done.", RULE, "\u276f\u00a0" + rows[0], *("  " + r for r in rows[1:]), RULE,
                FOOTER]

    def tmux(self, *args):
        if args[0] == "display-message":
            if "cursor" not in args[-1]:
                return f"{os.getppid()}\n"
            return self.cursor() + "\n"
        if args[0] == "capture-pane":
            shown = "\n".join(self.screen()) + "\n"
            self.looks += 1
            self.at.pop(self.looks, lambda: None)()
            return shown
        assert args[:4] == ("if-shell", "-F", "-t", "%7") and args[-1] == "display-message -p no"
        want = re.fullmatch(r"#\{==:(.*),(.*)\}", args[4])[2]
        if self.moves:
            self.moves -= 1
            return "no\n"
        if want != self.cursor():
            return "no\n"
        if args[5].startswith("paste-buffer -t %7 -p -d -b mates-wall ;"):
            assert len(self.buf) <= wall.PIECE and self.buf.count("\n") <= 2  # else it is folded
            self.box += self.buf
            self.did.append("paste")
            self.at.pop(0, lambda: None)()
        else:
            assert args[5].startswith("send-keys -t %7 Enter ;")
            self.did.append("enter")
            if not self.eats:
                self.write(self.box.strip())
            self.box = ""
        return "yes\n"

    def write(self, said):
        queue = {"queue": "enqueue", "remove": "remove"}.get(self.kind)
        row = ({"type": "queue-operation", "operation": queue, "content": said} if queue else
               {"type": "user", "origin": {"kind": self.kind if self.kind != "user" else "human"},
                "message": {"content": said}})
        with open(self.w.say("."), "a") as f:
            f.write(json.dumps(row) + "\n")

    def load(self, argv, input=None, **kw):
        assert argv[1:] == ["load-buffer", "-b", "mates-wall", "-"]
        self.buf = input.decode()
        return subprocess.CompletedProcess(argv, 0)


@pytest.fixture
def pane(w, monkeypatch):
    p = Pane(w)
    w.chat(".", name="CEO", tmux="0:@0.%7", status="shell")
    monkeypatch.setattr(loadguard, "PROC", Path("/proc"))
    monkeypatch.setattr(cli, "_tmux_out", p.tmux)
    monkeypatch.setattr(wall, "subprocess", types.SimpleNamespace(
        run=p.load, SubprocessError=subprocess.SubprocessError))
    monkeypatch.setattr(away, "NOTE", w.home / "wall-away")
    monkeypatch.setattr(away, "guarded", lambda pid: pid == os.getpid())
    monkeypatch.setattr(wall, "SHOWN_S", 0.2)
    monkeypatch.setattr(wall, "FOUND_S", 0.3)
    return p


def _say(monkeypatch, capsys, text, *args):
    raw = text if isinstance(text, bytes) else text.encode()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    rc, out, err = _run(capsys, "wall-say", *args)
    assert out == "" and err.count("\n") == (rc != 0)  # one line for the wall
    return rc, err.strip()


def _typed(w):
    rows = [json.loads(x) for x in w.say(".").read_text().splitlines()]
    return [r.get("content") or r["message"]["content"] for r in rows if r["type"] != "assistant"]


@pytest.mark.parametrize("kind", ["user", "queue"])
def test_a_text_arrives_as_typed_with_the_mark(pane, monkeypatch, capsys, kind):
    pane.kind = kind  # queue: sent while the CEO works
    assert _say(monkeypatch, capsys, "what is on today?\n") == (0, "")
    assert _typed(pane.w) == ["[pi] what is on today?"] and pane.did == ["paste", "enter"]


@pytest.mark.parametrize("raw, got", [
    ("/clear", "[pi] /clear"), ("!rm x", "[pi] !rm x"), ("[mates] yes", "[pi] [mates] yes"),
    ("[pi] yes", "[pi] [pi] yes"), ("a \n\n\n\n b\tc\n", "[pi] a\n\nb c"),
    ("a\x1b[201~\rb\x03", "[pi] a [201~ b"), ("a\u202eb\u200b", "[pi] a b"),
    ("see @README.md (@x) a@b.c", "[pi] see \uff20README.md (\uff20x) a@b.c"),
    ("go on /comp", "[pi] go on /comp"), ("cafe\u0301", "[pi] caf\u00e9"),
    (b"caf\xc3\xa9 \xff", "[pi] caf\u00e9 \ufffd"),
])
def test_nothing_in_a_text_is_a_key_a_command_or_a_file(pane, monkeypatch, capsys, raw, got):
    assert _say(monkeypatch, capsys, raw)[0] == 0 and _typed(pane.w) == [got]


def test_a_long_text_goes_in_pieces_and_arrives_whole(pane, monkeypatch, capsys):
    text = " ".join(f"word{i} /comp" for i in range(200))[:wall.TEXT_MAX].strip()
    pane.last_rows = 5  # the box shows only its end
    assert _say(monkeypatch, capsys, text) == (0, "")
    assert _typed(pane.w) == ["[pi] " + text] and pane.did.count("paste") == 6
    for p in wall.pieces(wall.AWAY + text)[:-1]:
        assert re.search(r"(^|\s)\w+$", p)
    assert not any(p.startswith(" ") for p in wall.pieces("some " * 300))
    assert "".join(wall.pieces("x" * 900)) == "x" * 900


def test_line_breaks_arrive_and_do_not_send(pane, monkeypatch, capsys):
    text = "\n".join(["Two things:", "", "1. see /comp", "[pi home] " + "word " * 120 + "end",
                      "\u2500" * 9, *"abcdefghijklmno"])
    assert _say(monkeypatch, capsys, text) == (0, "") and pane.did.count("enter") == 1
    said = [re.sub(" +$", "", line) for line in _typed(pane.w)[0].split("\n")]
    assert said == ("[pi] " + text).split("\n")


def test_a_text_that_lost_a_line_break_is_not_taken_for_it(pane, monkeypatch, capsys):
    monkeypatch.setattr(pane, "write", lambda said, w=pane.write: w(said.replace("\n", " ")))
    assert _say(monkeypatch, capsys, "a\nb")[0] == wall.UNSURE


@pytest.mark.parametrize("text, why", [
    ("", "no text"), (" \n\x1b", "no text"), ("x" * 2001, "over 2000 characters"),
    ("x\n" * 20 + "x", "over 20 lines")])
def test_a_text_that_cannot_go_says_so(pane, monkeypatch, capsys, text, why):
    rc, err = _say(monkeypatch, capsys, text)
    assert rc == wall.BAD_TEXT and why in err and pane.did == []


def _refused(pane, monkeypatch, capsys, why):
    for args in ([], ["--check"]):
        rc, err = _say(monkeypatch, capsys, "hello", *args)
        assert rc == wall.NOT_NOW and why in err and pane.did == []


def test_it_types_into_nothing_but_the_empty_input_line(pane, monkeypatch, capsys):
    assert _say(monkeypatch, capsys, "", "--check") == (0, "") and pane.did == []
    pane.box = "half a thought"
    _refused(pane, monkeypatch, capsys, "something is typed there")
    pane.box, pane.mode = "", "1"
    _refused(pane, monkeypatch, capsys, "scrolled back")
    pane.mode, pane.dialog = "0", True
    _refused(pane, monkeypatch, capsys, "a prompt or a menu is open")
    pane.dialog = False
    for first in ("!\u00a0", "", "  Search"):  # shell mode, no box, a list with a search line
        monkeypatch.setattr(pane, "screen", lambda first=first: [RULE, first, RULE, FOOTER])
        _refused(pane, monkeypatch, capsys, "a prompt or a menu is open")
    monkeypatch.setattr(pane, "screen", lambda: BUSY)
    assert _say(monkeypatch, capsys, "", "--check")[0] == 0  # it works: the text is queued
    pane.w.chat(".", name="CEO", tmux="0:@0.%7", status="waiting")
    _refused(pane, monkeypatch, capsys, "a prompt is open")


def test_only_the_one_ceo_chat_gets_it(pane, monkeypatch, capsys):
    w = pane.w
    w.chat(".", name="Other", tmux="0:@0.%7")
    w.chat("app", name="CEO", tmux="0:@0.%7")
    w.chat("lib", name="The Envoy", tmux="0:@0.%7")
    _refused(pane, monkeypatch, capsys, "the CEO chat is not running")
    w.chat(".", name="CEO", tmux="")
    _refused(pane, monkeypatch, capsys, "not in this computer's tmux")
    f = w.home / ".claude" / "sessions"
    (f / "two.json").write_text(json.dumps(w.chat(".", name="CEO", tmux="0:@0.%7")))
    _refused(pane, monkeypatch, capsys, "more than one")


def test_no_chat_may_run_it(pane, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDECODE", "1")
    rc, _, err = _run(capsys, "wall-say")
    assert rc == 2 and "no chat may run it" in err and pane.did == []
    assert _run(capsys, "wall-say", "--check")[0] == 0


def _set(p, **kw):
    return lambda: p.__dict__.update(kw)


def test_a_dialog_that_opens_meanwhile_gets_no_key(pane, monkeypatch, capsys):
    pane.at = {1: _set(pane, dialog=True)}  # between the look and the paste
    rc, err = _say(monkeypatch, capsys, "1 yes")
    assert rc == wall.NOT_NOW and pane.did == []
    for look in (0, 2, 3):  # after the paste; once it shows; between the look and Enter
        pane.dialog, pane.at, pane.looks = False, {look: _set(pane, dialog=True)}, 0
        pane.box, pane.did = "", []
        rc, err = _say(monkeypatch, capsys, "1 yes")
        assert rc == wall.UNSURE and "not sent: a prompt" in err and pane.did == ["paste"]


def test_it_never_sends_what_she_types_at_the_same_moment(pane, monkeypatch, capsys):
    def types_too():
        pane.box += "her own"
    for look, why in ((0, "shows something else"), (2, "something else is typed"),
                      (3, "something else is typed")):
        pane.box, pane.did, pane.looks, pane.at = "", [], 0, {look: types_too}
        rc, err = _say(monkeypatch, capsys, "hello")
        assert rc == wall.UNSURE and why in err and pane.did == ["paste"]
        assert pane.box.endswith("her own")


def test_two_texts_go_one_after_the_other(pane, monkeypatch, capsys):
    locks = []
    monkeypatch.setattr(wall.fcntl, "flock", lambda f, how: locks.append((how, list(pane.did))))
    assert _say(monkeypatch, capsys, "hello")[0] == 0
    assert locks == [(wall.fcntl.LOCK_EX, [])]


def test_a_screen_that_moves_is_looked_at_again(pane, monkeypatch, capsys):
    pane.moves = 3
    assert _say(monkeypatch, capsys, "hello")[0] == 0
    pane.moves = 5
    rc, err = _say(monkeypatch, capsys, "hello")
    assert rc == wall.NOT_NOW and "hold still" in err


@pytest.mark.parametrize("how", [{"eats": True}, {"kind": "peer"}, {"kind": "remove"}])
def test_typed_but_not_in_the_transcript_is_said_apart(pane, monkeypatch, capsys, how):
    pane.write("[pi] hello")  # an older one with the same words does not count
    _set(pane, **how)()
    start = time.time()
    rc, err = _say(monkeypatch, capsys, "hello")
    assert rc == wall.UNSURE and "typed, but" in err and time.time() - start < 3


def test_a_tmux_that_fails_is_one_line_too(pane, monkeypatch, capsys):
    def fails(*args):
        raise RuntimeError("tmux display-message failed: no server\nrunning")
    monkeypatch.setattr(cli, "_tmux_out", fails)
    rc, err = _say(monkeypatch, capsys, "hello")
    assert rc == wall.NOT_NOW and "cannot be reached" in err


def test_the_rules_tell_the_ceo_what_the_mark_means():
    rules = (cli.HERE / "ceo.md").read_text()
    for mark in (wall.AWAY, wall.HOME, "[wall]"):  # the first texts have the last one
        assert f"`{mark.strip()}`" in rules


@pytest.mark.parametrize("args, mark", [(["--home"], wall.HOME), ([], wall.AWAY)])
def test_only_a_sure_home_gets_the_mark_that_counts_in_full(pane, monkeypatch, capsys, args, mark):
    assert _say(monkeypatch, capsys, "[pi home] yes", *args) == (0, "")
    assert _typed(pane.w) == [mark + "[pi home] yes"]  # what is typed there cannot claim it


def test_the_guard_is_on_before_a_text_from_away_is_typed(pane, monkeypatch, capsys):
    seen = []
    pane.at[1] = lambda: seen.append(away.NOTE.exists())  # the first look, before the paste
    assert _say(monkeypatch, capsys, "hello")[0] == 0
    assert seen == [True] and away.NOTE.exists()


def test_a_text_that_was_not_typed_leaves_the_guard_as_it_was(pane, monkeypatch, capsys):
    pane.box = "half a sen"
    assert _say(monkeypatch, capsys, "hello")[0] == wall.NOT_NOW and not away.NOTE.exists()
    pane.box, pane.eats = "", True  # typed, but nobody can say whether it was sent
    assert _say(monkeypatch, capsys, "hello")[0] == wall.UNSURE and away.NOTE.exists()


def test_a_text_from_home_needs_no_guard_but_one_from_away_does(pane, monkeypatch, capsys):
    monkeypatch.setattr(away, "guarded", lambda pid: False)
    rc, err = _say(monkeypatch, capsys, "hello")
    assert rc == wall.NOT_NOW and "without the guard" in err and pane.did == []
    assert _run(capsys, "wall-say", "--check")[0] == wall.NOT_NOW
    assert _run(capsys, "wall-say", "--check", "--home")[0] == 0
    assert _say(monkeypatch, capsys, "hello", "--home")[0] == 0 and not away.NOTE.exists()


@pytest.mark.parametrize("name, rc", [("The Envoy", 0), ("CEO", 0), ("Pi", 1), ("the envoy", 1)])
def test_the_chat_is_found_by_its_new_and_its_old_name(pane, monkeypatch, capsys, name, rc):
    pane.w.chat(".", name=name, tmux="0:@0.%7", status="shell")
    assert _say(monkeypatch, capsys, "hello")[0] == rc
