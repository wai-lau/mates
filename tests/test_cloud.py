"""`mates cloud` (cloud.py): how to use a cloud box, and starting one. No test reaches the real
`claude` or `gh`: both are scripts on PATH that note what they were given."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import os
import subprocess
import time

import pytest

import cli
import cloud
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)

SAID = ("\x1b7\x1b8Created cloud session: Long sims\r\n"
        "View: https://claude.ai/code/session_01Ab?from=cli")
MINE = {"visibility": "PRIVATE", "viewerPermission": "ADMIN"}


def _git(at, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=at, check=True,
                   capture_output=True)


@pytest.fixture
def box(w, tmp_path, monkeypatch):
    """The repo `game` in ~/src, pushed, with this command run from its chat."""
    root = w.src / "game"
    w.chat("game")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "a")
    _git(root, "remote", "add", "origin", "git@github.com:o/game.git")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    w.at("game", monkeypatch)
    monkeypatch.chdir(root)
    bin_ = tmp_path / "fakebin"
    bin_.mkdir()

    def script(name, text, code=0):
        said = tmp_path / f"{name}.said"
        said.write_text(text)
        (bin_ / name).write_text(
            f'#!/bin/bash\nprintf "%s\\0" "$PWD" "$@" > {tmp_path}/{name}.got\n'
            f"cat {said}\nexit {code}\n")
        (bin_ / name).chmod(0o755)

    w.script, w.root = script, root
    w.got = lambda: (tmp_path / "claude.got").read_text().split("\0")[:-1]
    w.asked = (tmp_path / "claude.got").exists
    script("claude", SAID)
    script("gh", json.dumps(MINE))
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    return w


def test_a_box_is_started_from_the_repo_and_listed(box, capsys):
    code, out, err = _run(capsys, "cloud", "start", "run the 'sims' $HOME")
    assert code == 0 and "'Long sims' runs from main: session_01Ab\n" in out, err
    at, *argv = box.got()
    assert at == str(box.root) and argv[:3] == ["--model", "haiku", "--cloud"]
    assert argv[3].startswith("run the 'sims' $HOME\n\nRules for this machine") and len(argv) == 4
    code, out, _ = _run(capsys, "cloud")
    assert code == 0 and "ListAgents" in out and "Long sims (game, 0 min ago) session_01Ab" in out


@pytest.mark.parametrize("d, push", [
    (MINE, True), ({**MINE, "visibility": "PUBLIC"}, False),
    ({**MINE, "viewerPermission": "WRITE"}, False), (None, False)])
def test_results_are_pushed_only_to_a_private_repo_of_her_own(box, capsys, d, push):
    box.script("gh", json.dumps(d) if d else "not signed in", 0 if d else 1)
    assert _run(capsys, "cloud", "start", "run it")[0] == 0
    assert ("Push nothing" in box.got()[-1]) is not push
    assert ("your own claude/ branch only" in box.got()[-1]) is push


def _private(box):
    d = box.home / ".config" / "mates"
    d.mkdir(parents=True, exist_ok=True)
    (d / "private").write_text(f"{box.root}\n")


def _no_repo(box):
    """git then finds the repo around ~/src: the owner's dotfiles."""
    subprocess.run(["rm", "-rf", str(box.root / ".git")], check=True)
    _git(box.home, "init", "-q")


@pytest.mark.parametrize("change, why", [
    (_private, "private folder"),
    (_no_repo, "no repo of its own"),
    (lambda b: _git(b.root, "commit", "-q", "--allow-empty", "-m", "b"), "push the branch first"),
    (lambda b: _git(b.root, "checkout", "-q", "--detach"), "no branch is checked out"),
    (lambda b: _git(b.root, "remote", "set-url", "origin", "git@host:o/g.git"), "from GitHub"),
])
def test_what_may_not_or_cannot_go_there_is_refused(box, capsys, change, why):
    change(box)
    code, _, err = _run(capsys, "cloud", "start", "run it")
    assert code == 2 and why in err and not box.asked()


def test_a_chats_own_work_starts_none_past_the_pace_line(box, capsys):
    box.own("game", "tidy")
    box.usage(used=90)
    code, _, err = _run(capsys, "cloud", "start", "run it")
    assert code == 2 and "may not go on" in err and not box.asked()


@pytest.mark.parametrize("said, why", [
    ("\x1b[2JTrust this folder?\n/x", "does not trust"),
    ("Error: no \x1b[1mlogin\x1b[0m", "no login")])
def test_a_start_that_fails_says_why_and_is_not_listed(box, capsys, said, why):
    box.script("claude", said, 1)
    code, _, err = _run(capsys, "cloud", "start", "run it")
    assert code == 1 and why in err and not cloud.boxes()


def test_the_list_is_the_repos_own_and_everywhere_for_the_ceo(box, capsys, monkeypatch):
    now = time.time()
    ages = {"game": 60, "app": 60, "old": cloud.KEEP_S + 60}
    rows = [{"at": now - ago, "id": f"session_{n}", "name": n, "root": str(box.src / n),
             "what": "x", "branch": "main"} for n, ago in ages.items()]
    cloud._file().parent.mkdir(parents=True, exist_ok=True)
    cloud._file().write_text("".join(json.dumps(r) + "\n" for r in rows) + "broken\n")
    out = _run(capsys, "cloud")[1]
    assert "session_game" in out and "session_app" not in out
    monkeypatch.setenv("MATES_CEO", "1")
    out = _run(capsys, "cloud")[1]
    assert "session_game" in out and "session_app" in out and "session_old" not in out


def test_every_lead_hears_of_it_from_mates_followers(box, capsys):
    assert "`mates cloud`" in _run(capsys, "followers")[1]
    assert "cloud" in cli.OPEN_COMMANDS


def test_only_a_claude_session_starts_one(box, capsys, monkeypatch):
    for k in ("CLAUDECODE", "MATES_LEAD"):
        monkeypatch.delenv(k, raising=False)
    code, _, err = _run(capsys, "cloud", "start", "run it")
    assert code == 2 and "only from a Claude session" in err and not box.asked()
    assert _run(capsys, "cloud")[0] == 0
