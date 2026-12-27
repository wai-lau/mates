"""`mates <command> --help` prints the command's usage, wherever it is asked, and is no refusal in
the feedback log (the retro for 2026-12-26: `mates check --help` was refused)."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)
import pytest

import cli
import feedback
from cli_harness import _env, m  # noqa: F401  (fixtures)


@pytest.mark.parametrize("flag", ["-h", "--help"])
@pytest.mark.parametrize("cmd", sorted(cli.COMMANDS))
def test_every_command_prints_its_usage(m, monkeypatch, cmd, flag):
    for k in ("CLAUDECODE", "MATES_LEAD"):  # from her shell too
        monkeypatch.delenv(k, raising=False)
    code, out, err = m.run(cmd, flag)
    assert code == 0 and out.startswith("usage: ") and f"mates {cmd}" in out, out + err
    assert not err and not feedback.path().exists()


def test_check_prints_it_after_the_pane_too_but_not_for_the_checks_own_flag(m):
    code, out, _ = m.run("check", 1, "--help")
    assert code == 0 and out.startswith("usage: mates check N")
    code, out, _ = m.run("check", 1, "--", "echo", "--help")
    assert not out.startswith("usage:")
