"""`mates restart` and `mates runtime` on a pane whose side panel covers the input box."""

# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)
import pytest

import cli
from cli_harness import _capture, _env, m  # noqa: F401  (fixtures)
from test_opencode_panel import NARROW_PANEL, ONLY_PANEL, _panel_toggle_hook

TOGGLE = "send-keys -t %1 C-x b"
RESPAWN = "respawn-pane"


@pytest.fixture
def covered(m, monkeypatch, request):
    monkeypatch.setattr(cli, "PANEL_REDRAW_S", 0)
    _capture(m, request.param)
    _panel_toggle_hook(m)
    return m


@pytest.mark.parametrize("covered", [NARROW_PANEL, ONLY_PANEL], indirect=True)
def test_a_covered_empty_box_is_no_reason_to_refuse(covered):
    code, _, err = covered.run("restart", 1)
    assert code == 0, err
    calls = covered.tmux_calls()
    toggles = [i for i, c in enumerate(calls) if c == TOGGLE]
    respawn = next(i for i, c in enumerate(calls) if c.startswith(RESPAWN))
    assert len(toggles) == 2 and toggles[1] < respawn  # no key reaches the new qwen


@pytest.mark.parametrize("covered", [ONLY_PANEL], indirect=True)
def test_text_behind_the_panel_still_refuses_and_the_panel_comes_back(covered):
    (covered.t / "wide-screen").write_text(
        "     reply\n\n  ┃\n  ┃  half a sentence of hers\n  ┃\n  ┃  Build · qwen local\n  ╹"
        + "▀" * 60
        + "\n   /home/wai/src/x    40.5K (31%)  ctrl+p commands\n")
    code, _, err = covered.run("restart", 1)
    assert code != 0 and "holding text" in err
    calls = covered.tmux_calls()
    assert calls.count(TOGGLE) == 2 and not any(c.startswith(RESPAWN) for c in calls)


def test_a_readable_box_presses_no_key(m):
    code, _, err = m.run("restart", 1)
    assert code == 0, err
    assert TOGGLE not in m.tmux_calls()
