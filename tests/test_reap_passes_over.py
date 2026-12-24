"""`mates reap` in a repo it cannot look into: the sandbox refuses to mount the folder, or the
folder is gone. It says so in one line and carries on (the retro for 2026-12-23: a refusal ended
the watcher, and with it the memory watch of that lead)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import subprocess

import pytest

import cli
import session
from cli_harness import _env, _idle_since, _old_chat, m  # noqa: F401  (fixtures)

REFUSAL = "qwen: refusing to mount /home/x (/, your home or above it, or a secret path)\n"


@pytest.fixture
def refused(monkeypatch):
    calls = []

    def opencode_db(root):
        calls.append(root)
        raise subprocess.CalledProcessError(2, ["qwen", "opencode-dir"], stderr=REFUSAL)
    monkeypatch.setattr(session, "opencode_db", opencode_db)
    return calls


def test_a_repo_with_no_open_pane_is_never_looked_up(m, refused):
    st = m.state()
    st["qwens"][0].update(closed=True)
    session.save(str(m.root), st)
    code, out, err = m.run("reap")
    assert (code, out, err) == (0, "", "") and refused == []


def test_a_refused_folder_is_passed_over_in_one_line(m, refused):
    _idle_since(m, 7200)
    _old_chat(m, 7200)
    code, _, err = m.run("reap")
    assert code == 0 and "kill-pane -t %1" not in m.tmux_calls()
    assert err.count("\n") == 1 and err.startswith("mates reap: passed over ")
    assert "refusing to mount" in err


def test_a_folder_that_is_gone_is_named(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(session, "_qwen", lambda: "/bin/true")
    assert cli.reaper._sessions_db(str(tmp_path / "gone")) is None
    assert capsys.readouterr().err == \
        f"mates reap: passed over {tmp_path / 'gone'}: the folder no longer exists\n"
