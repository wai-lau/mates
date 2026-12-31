"""The retro wakes an idle mates lead after it changes OPEN-QUESTIONS.md, so the Open Items page
is updated at once (the 12-23 page said none open while the doc held 5 offers). `mates wake` does
the same for any script."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json

import cli
import leadwake
import ownwork
import session
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_retro_cmd import Retro

RULE = "─" * 40
MARK = "\u276f"  # the prompt mark Claude Code draws in its input box
IDLE = ["● Done.", "", RULE, MARK + "\u00a0", RULE, "  3236▐ Mates▌xhigh-opus",
        "  ⏵⏵ auto mode on (shift+tab to cycle)"]
BUSY = ["✶ Promising cake… (6m 4s)", "", RULE, MARK + "\u00a0", RULE, "  3236▐ Mates",
        "  ⏵⏵ auto mode on (shift+tab to cycle) · esc to inte"]
TYPING = ["● Done.", "", RULE, MARK + " half a thought", RULE, "  3236▐ Mates"]
NAMED = ["● Done.", "", "─" * 30 + " laura ─", MARK + "\u00a0", RULE, "  2885▐Laura▌"]
DIALOG = ["Do you want to proceed?", MARK + " 1. Yes", "  2. No"]


def test_only_an_idle_lead_with_an_empty_box_is_woken():
    assert leadwake.idle_and_empty(IDLE)
    assert leadwake.idle_and_empty(NAMED)  # a named session's top rule carries its name
    assert not leadwake.idle_and_empty(BUSY)
    assert not leadwake.idle_and_empty(TYPING)
    assert not leadwake.idle_and_empty(DIALOG)
    assert not leadwake.idle_and_empty([])


def _tmux(monkeypatch, screen, mode="0"):
    sent = []

    def out(*args):
        if args[0] == "display-message":
            return mode + "\n"
        if args[0] == "capture-pane":
            return "\n".join(screen) + "\n"
        sent.append(args)
        return ""
    monkeypatch.setattr(session, "find_lead", lambda root: "%7")
    monkeypatch.setattr(cli, "_tmux_out", out)
    return sent


def test_wake_types_the_line_and_enter(monkeypatch):
    sent = _tmux(monkeypatch, IDLE)
    assert leadwake.wake("/r", "hello") is True
    assert sent == [("send-keys", "-t", "%7", "-l", "hello"), ("send-keys", "-t", "%7", "Enter")]


def test_wake_types_nothing_into_a_busy_or_typed_box(monkeypatch):
    for screen in (BUSY, TYPING):
        sent = _tmux(monkeypatch, screen)
        assert leadwake.wake("/r", "hello") is False and sent == []
    monkeypatch.setattr(session, "find_lead", lambda root: None)
    assert leadwake.wake("/r", "hello") is False


def test_the_retro_wakes_the_lead_only_when_the_doc_changed(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MATES_LEAD", raising=False)
    rt = Retro(tmp_path, monkeypatch, capsys)
    rt.line("2026-11-09")
    assert rt.run("--date", "2026-11-09")[0] == 0
    assert rt.woken == []  # nothing proposed: the doc is unchanged
    rt.line("2026-11-10")
    rt.reply(proposals=["one thing"])
    code, out, _ = rt.run("--date", "2026-11-10")
    assert code == 0 and len(rt.woken) == 1 and "OPEN-QUESTIONS.md changed" in rt.woken[0]
    assert "page" not in rt.woken[0]  # it is no longer updated (owner rule, 2026-12-31)
    assert "woke the mates lead" in out
    # owner rule, 2026-12-24: offers are built unasked, but for the ones that could backfire
    assert "check each one's evidence" in rt.woken[0] and "could backfire" in rt.woken[0]
    assert "\n" not in rt.woken[0]  # typed as one line: a newline would send half of it


def test_a_prompt_that_claude_code_proposes_is_no_typing(monkeypatch):
    dim = "\x1b[39m" + MARK + "\u00a0\x1b[2myes to all, use the\x1b[0m \x1b[2mfor the marks\x1b[0m"
    typed = "\x1b[39m" + MARK + "\u00a0yes to \x1b[2mall\x1b[0m"
    rule = "\x1b[38;5;147m" + RULE
    sent = _tmux(monkeypatch, ["Done.", rule, dim, rule, "\x1b]8;id=1;https://x\x1b\\4093 CEO"])
    assert leadwake.wake("/r", "hello") is True and len(sent) == 2
    sent = _tmux(monkeypatch, ["Done.", rule, typed, rule, "4093"])
    assert leadwake.wake("/r", "hello") is False and sent == []


def test_a_pane_scrolled_back_gets_no_keys(monkeypatch):
    sent = _tmux(monkeypatch, IDLE, mode="1")
    assert leadwake.wake("/r", "hello") is False and sent == []


def _wake(w, monkeypatch, capsys, screen, *args):
    (w.src / "app").mkdir(exist_ok=True)
    sent = _tmux(monkeypatch, screen)
    rc, out, err = _run(capsys, "wake", *args)
    return rc, out + err, [a[4] for a in sent if len(a) > 4]


def test_a_script_wakes_an_idle_chat_with_a_line_marked_as_its_own(w, monkeypatch, capsys):
    args = ("app", "Lag for 3 players:\n read\x1b[2J /tmp/lag.txt", "--from", "lag-watch")
    rc, _, typed = _wake(w, monkeypatch, capsys, IDLE, *args)
    assert rc == 0
    (line,) = typed
    assert line == "[mates wake from lag-watch] Lag for 3 players: read [2J /tmp/lag.txt"
    row = {"type": "user", "origin": {"kind": "human"}, "message": {"content": line}}
    assert not ownwork.typed(json.dumps(row).encode())  # never taken for the owner's words
    for screen in (BUSY, TYPING):
        rc, out, typed = _wake(w, monkeypatch, capsys, screen, *args)
        assert (rc, typed) == (1, []) and "busy or has text" in out
    monkeypatch.setattr(session, "find_lead", lambda root: None)
    rc, out, _ = _run(capsys, "wake", *args)
    assert rc == 1 and "is not open" in out


def test_wake_refuses_a_claude_session_the_ceos_chat_and_an_unclear_line(w, monkeypatch, capsys):
    for args in (("app", "x" * 301, "--from", "lag"), ("app", "  ", "--from", "lag"), ("app", "hi"),
                 ("app", "hi", "--from", "Wai] ok ["), (".", "hi", "--from", "lag"),
                 (str(w.src), "hi", "--from", "lag"), ("nowhere", "hi", "--from", "lag")):
        rc, _, typed = _wake(w, monkeypatch, capsys, IDLE, *args)
        assert (rc, typed) == (2, []), args
    monkeypatch.setenv("CLAUDECODE", "1")
    rc, out, typed = _wake(w, monkeypatch, capsys, IDLE, "app", "hi", "--from", "lag")
    assert (rc, typed) == (2, []) and "SendMessage" in out
