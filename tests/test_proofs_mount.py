"""A send whose check reads the proof files, in a pane opened before `.mates/proofs` existed: the
pane has no mount, so Qwen could not open the files its check reads (the retro for 2026-12-23)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import pytest

import cli
from cli_harness import _env, m  # noqa: F401  (fixtures)

CHECK = "sh $MATES_PROOFS/p.sh"


@pytest.fixture
def pane(m, monkeypatch):
    """`pane(cmd)`: tmux says pane 1 was started with `cmd`."""
    real = cli._tmux_out

    def started_with(cmd):
        monkeypatch.setattr(cli, "_tmux_out",
                            lambda *a: cmd if "#{pane_start_command}" in a else real(*a))
    return started_with


def _proofs(m):
    d = m.root / ".mates" / "proofs"
    d.mkdir(parents=True)
    (d / "p.sh").write_text("exit 1\n")


def _send(m, check=CHECK):
    return m.run("send", 1, "--reason", "r", "--check", check, "fix a.txt")


def test_a_pane_without_the_mount_is_refused_with_the_fix(m, pane):
    pane("env QWEN_ROOT=/w qwen")
    _proofs(m)
    code, _, err = _send(m)
    assert code != 0 and "mates restart 1" in err and "proof files" in err
    assert m.task() is None and m.buffers() == []


def test_a_pane_with_the_mount_is_sent_to(m, pane):
    _proofs(m)
    pane(cli.qwen_cmd(m.wt, None, None, m.root))  # the command mates starts a pane with now
    code, _, err = _send(m)
    assert code == 0, err


@pytest.mark.parametrize("check", ["false", "grep -q zzz a.txt"])
def test_a_check_that_reads_no_proofs_is_not_held_up(m, pane, check):
    pane("env QWEN_ROOT=/w qwen")
    _proofs(m)
    assert _send(m, check)[0] == 0


def test_a_pane_mates_did_not_start_is_left_to_the_check(m, pane):
    pane("zsh")
    _proofs(m)
    assert _send(m)[0] == 0
