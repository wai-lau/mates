"""A check whose output says a command or file is missing warns, though it exits 0 (the retro for
2026-12-22), and send's load test runs after its cheaper refusals."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import pytest

import cli
import loadguard
import review
from cli_harness import _env, m  # noqa: F401  (fixtures)


@pytest.mark.parametrize("line", [
    "sh: 1: gdlint: not found", "bash: line 1: gdlint: command not found",
    "cat: x.gd: No such file or directory", "/usr/bin/python3: No module named ruff"])
def test_missing_tool_names_the_line(line):
    assert review.missing_tool(f"start\n{line}\n0 warnings\n") == line


@pytest.mark.parametrize("out", ["", "1085 passed", "test_page_not_found passed",
                                 "0 warnings found"])
def test_a_clean_output_names_nothing(out):
    assert review.missing_tool(out) is None


def _check_gives(monkeypatch, code, out):
    monkeypatch.setattr(cli, "run_check", lambda *a: (code, out))


def test_a_green_check_with_a_missing_tool_warns(m, monkeypatch):
    _check_gives(monkeypatch, 0, "sh: 1: gdlint: not found\n0 warnings\n")
    code, _, err = m.run("check", 1, "--", "x")
    assert code == 0 and "gdlint: not found" in err and "tested nothing" in err
    _check_gives(monkeypatch, 0, "all good\n")
    assert "tested nothing" not in m.run("check", 1, "--", "x")[2]


def test_the_base_check_warns_too(m, monkeypatch):
    _check_gives(monkeypatch, 1, "cat: data.txt: No such file or directory\n")
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "x", "task")
    assert code == 0 and "red only because of that" in err


def test_the_base_check_passing_without_its_tool_says_so(m, monkeypatch):
    _check_gives(monkeypatch, 0, "sh: 1: gdlint: not found\n")
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "x", "task")
    assert code != 0 and "proves nothing" in err and "gdlint: not found" in err


def test_a_send_refused_elsewhere_logs_no_forced_load(m, monkeypatch):
    monkeypatch.setattr(loadguard, "load_refusal", lambda *a, **k: "no room")
    _check_gives(monkeypatch, 0, "")
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "x", "--despite-load", "task")
    assert code != 0 and "proves nothing" in err
    assert [r for r in m.log() if r.get("event") == "despite-load"] == []
    _check_gives(monkeypatch, 1, "")
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "x", "--despite-load", "task")
    assert code == 0, err
    assert len([r for r in m.log() if r.get("event") == "despite-load"]) == 1
