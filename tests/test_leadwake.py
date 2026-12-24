"""The retro wakes an idle mates lead after it changes OPEN-QUESTIONS.md, so the Open Items page
is updated at once (the 12-23 page said none open while the doc held 5 offers)."""
import cli
import leadwake
import session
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


def _tmux(monkeypatch, screen):
    sent = []

    def out(*args):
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
    assert code == 0 and len(rt.woken) == 1 and "Open Items page" in rt.woken[0]
    assert "woke the mates lead" in out
    # owner rule, 2026-12-24: offers are built unasked, but for the ones that could backfire
    assert "check each one's evidence" in rt.woken[0] and "could backfire" in rt.woken[0]
    assert "\n" not in rt.woken[0]  # typed as one line: a newline would send half of it
