"""OpenCode's side panel: kept open, showing the task, and squeezing the chat."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import json
import os

import pytest

import cli

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, IDLE_FOOTER, _capture, _checked_and_diffed, _used_screen
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


# --- OpenCode's side panel stays open (owner rule, 2026-11-18: always have the right pane open for Qwen
# like now, taking priority over the chat window; ctrl+x b is the shortcut to open the panel if the pane is
# ever resized too small to have both). In a chat, OpenCode 1.19.5 shows the
# panel by default and squeezes the chat to keep it; Ctrl+X B toggles it. With the panel hidden
# the context figure moves into the footer, which is how mates tells; it then presses Ctrl+X B.

PANEL_SHOWN = ["   ⬝⬝⬝⬝⬝⬝⬝⬝  esc interrupt                     • OpenCode 1.19.5"]


PANEL_HIDDEN = ["   ⬝⬝■■■■■■  esc        9.4K (14%)ctrl+p", "             interrupt            commands"]


HOME_FOOTER = ["                                                      tab agents  ctrl+p commands"]


# a real 168x26 pane with the panel open (2026-11-18): the context figure shows in the footer too
PANEL_SHOWN_WIDE = ["   ⬝■■■■■■⬝  esc interrupt" + " " * 70 + "36.0K (55%)  ctrl+p commands    • OpenCode 1.19.5", ""]


@pytest.mark.parametrize("footer", [PANEL_HIDDEN, IDLE_FOOTER])  # IDLE_FOOTER: a real 53-column pane
def test_wait_reopens_a_hidden_panel(m, footer):
    m.send()
    _capture(m, _used_screen(EMPTY_BOX, footer))
    m.run("wait", 1, "--timeout", "0.3")
    assert "send-keys -t %1 C-x b" in m.tmux_calls()


def test_wait_leaves_a_shown_panel_and_the_start_screen_alone(m):
    m.send()
    for footer in (PANEL_SHOWN, HOME_FOOTER, PANEL_SHOWN_WIDE):
        _capture(m, _used_screen(EMPTY_BOX, footer))
        m.run("wait", 1, "--timeout", "0.2")
    assert not any(c.startswith("send-keys -t %1 C-x") for c in m.tmux_calls())


# --- the panel shows the task (owner rule, 2026-11-18: show the overall plan and/or the instigating prompt
# in that Qwen panel): send writes the lead's brief to a private folder per pane, bin/qwen
# mounts it read-only (panes only, never checks), and a TUI plugin shows it at the top of
# OpenCode's side panel; Qwen keeps its plan in OpenCode's todo list, shown below it.

def test_send_writes_the_brief_for_the_panel_and_merge_clears_it(m):
    m.send("PANEL-BRIEF fix a.txt")
    d = cli.brief_dir(str(m.root), 1)
    assert (d / "brief.md").read_text().startswith("PANEL-BRIEF")
    assert os.stat(d / "brief.md").st_mode & 0o777 == 0o600 and os.stat(d).st_mode & 0o777 == 0o700
    _checked_and_diffed(m)
    assert m.run("merge", 1)[0] == 0
    assert not (d / "brief.md").exists()


def test_discard_clears_the_brief(m):
    m.send("PANEL-BRIEF fix a.txt")
    assert m.run("discard", 1, "--share", "0")[0] == 0
    assert not (cli.brief_dir(str(m.root), 1) / "brief.md").exists()


def test_panes_get_the_brief_folder_checks_do_not(m):
    cmd = cli.qwen_cmd(str(m.wt), None, None, str(m.root))
    assert f"QWEN_BRIEF={cli.brief_dir(str(m.root), 1)}" in cmd and cli.brief_dir(str(m.root), 1).is_dir()
    assert "QWEN_BRIEF" in cli.SANDBOX_VARS  # cleared before every launch, so a check never gets one
    assert "QWEN_BRIEF" not in cli.sandbox_env(str(m.root), None)


def test_qwen_note_asks_for_the_plan_as_todos():
    note = (cli.HERE.parent / "bin" / "qwen-sandbox.md").read_text()
    assert "todo" in note.lower()


def test_qwen_note_says_linters_run_lead_side():
    """A pane spent an hour looking for a linter that runs only on the lead's side."""
    note = (cli.HERE.parent / "bin" / "qwen-sandbox.md").read_text()
    assert "lead's side" in note and "don't look for the tool" in note


def test_tui_config_loads_the_brief_plugin():
    tui = json.loads((cli.HERE.parent / "bin" / "qwen-tui" / "tui.json").read_text())
    assert "file:///opt/qwen-tui/brief.js" in tui["plugin"]
    js = (cli.HERE.parent / "bin" / "qwen-tui" / "brief.js").read_text()
    assert "sidebar_content" in js and "/opt/mates-brief/brief.md" in js
    # todo > brief (Wai, 2026-11-18): the brief hides while OpenCode's todo section shows
    assert "api.state.session.todo(" in js and 'status !== "completed"' in js
    # the todo list right under the title (Wai, 2026-11-20): OpenCode's own section is off
    assert tui["plugin_enabled"]["internal:sidebar-todo"] is False and "MARK" in js


# --- a chat squeezed by the side panel (owner rule, 2026-11-18: close the pane, send the work, then reopen
# the pane): OpenCode keeps its panel at about 44 columns and shrinks the chat, so in a narrow pane
# the input box is too narrow to read (its placeholder is cut and reads as typed text). Then send
# and answer close the panel (Ctrl+X B), check the box and paste, and open it again.

PANEL_IDLE = "   /home/wai/src/x/.claude/  • OpenCode 1.19.5"  # idle, panel open (a real 87-column pane)


NARROW_PANEL = ("     earlier reply\n" * 20 + "  ┃\n  ┃  Ask any\n  ┃\n  ┃  Build\n  ╹" + "▀" * 9
                + "\n" + PANEL_IDLE + "\n")


ONLY_PANEL = " Todo\n [ ] Run the check command\n\n Context\n 40,450 tokens\n" + "\n" * 9 + (
    " /home/wai/src/x/.claude/worktrees/\n mates-qwen-1:mates/qwen-1\n\n • OpenCode 1.19.5\n")


def _panel_toggle_hook(m):
    """tmux send-keys C-x b: the first press shows the full-width chat, the second the squeeze."""
    wide = m.t / "wide-screen"
    wide.write_text("     earlier reply\n" * 20 + '  ┃  Ask anything… "Fix a TODO in the codebase"\n')
    narrow = m.t / "narrow-screen"
    narrow.write_text(NARROW_PANEL)
    hook = m.t / "on-enter"
    hook.write_text(f"""#!/bin/sh
case "$(tail -1 '{m.t}/tmux.log')" in *"C-x b"*)
  if [ "$(grep -c 'C-x b' '{m.t}/tmux.log')" = 1 ]; then cp '{wide}' '{m.t}/capture'; else cp '{narrow}' '{m.t}/capture'; fi;;
esac
""")
    hook.chmod(0o755)


@pytest.mark.parametrize("screen", [NARROW_PANEL, ONLY_PANEL])
def test_send_closes_a_squeezing_panel_then_reopens_it(m, monkeypatch, screen):
    """ONLY_PANEL: a pane of 41 columns, where the panel covers the whole chat (2026-12-31)."""
    monkeypatch.setattr(cli, "PANEL_REDRAW_S", 0)
    monkeypatch.setattr(cli, "BOX_WAIT_S", 0)
    _capture(m, screen)
    _panel_toggle_hook(m)
    code, _, err = m.run("send", 1, "--reason", "r", "--files", "a.txt", "SQUEEZED task")
    assert code == 0, err
    calls = m.tmux_calls()
    toggles = [i for i, c in enumerate(calls) if c == "send-keys -t %1 C-x b"]
    pastes = [i for i, c in enumerate(calls) if c.startswith("paste-buffer")]
    assert len(toggles) == 2 and toggles[0] < pastes[0] and toggles[1] > pastes[-1]
    assert any("SQUEEZED task" in b for b in m.buffers())


def test_a_wide_chat_keeps_its_panel(m):
    m.send("WIDE task")
    assert not any(c == "send-keys -t %1 C-x b" for c in m.tmux_calls())
