"""`mates worktrees` (worktrees.py): only a finished worktree goes, and every doubt keeps it."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import os
import subprocess
import time

import pytest

import cli
import worktrees
from ceo_world import _env, w  # noqa: F401  (fixtures)


def _git(at, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=at,
                          check=True, capture_output=True, text=True).stdout.strip()


class Game:
    """The repo `game`, whose origin/main is at its first commit, and worktrees beside it."""

    def __init__(self, w, tmp_path, monkeypatch):
        self.root = w.src / "game"
        self.root.mkdir()
        _git(self.root, "init", "-q", "-b", "main")
        (self.root / ".gitignore").write_text("node_modules\n*.pyc\nnotes/\ndist\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "a")
        _git(self.root, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.prs = tmp_path / "prs.json"
        self.prs.write_text("[]")
        gh = tmp_path / "fakebin" / "gh"
        gh.parent.mkdir()
        gh.write_text(f"#!/bin/sh\ncat {self.prs} || exit 1\n")
        gh.chmod(0o755)
        monkeypatch.setenv("PATH", f"{gh.parent}:{os.environ['PATH']}")
        monkeypatch.setenv("CLAUDECODE", "1")
        monkeypatch.setattr(worktrees, "LOG", tmp_path / "log" / "worktrees.jsonl")
        monkeypatch.setattr(worktrees, "UNITS", tmp_path / "units")

    def add(self, name="one", days=2, *how):
        at = self.root.parent.parent / name
        _git(self.root, "worktree", "add", "-q", str(at), *(how or ("-b", f"b-{name}")))
        self.age(at, days)
        return at

    def age(self, at, days=2):
        log = _git(at, "rev-parse", "--absolute-git-dir") + "/logs/HEAD"
        os.utime(log, (time.time() - days * 86400,) * 2)

    def commit(self, at, text="work"):
        (at / "file").write_text(text)
        _git(at, "add", "-A")
        _git(at, "commit", "-q", "-m", text)
        self.age(at)
        return _git(at, "rev-parse", "HEAD")

    def pr(self, branch, state, head):
        self.prs.write_text(json.dumps([{"headRefName": branch, "state": state,
                                         "headRefOid": head}]))


@pytest.fixture
def game(w, tmp_path, monkeypatch):
    return Game(w, tmp_path, monkeypatch)


def _run(capsys, *args):
    assert cli.main(["worktrees", *args]) == 0
    return capsys.readouterr().out


def test_a_finished_one_is_named_and_goes_only_when_asked(game, capsys):
    at = game.add()
    (at / "node_modules" / "x").mkdir(parents=True)
    (at / "web" / "dist").mkdir(parents=True)
    (at / "web" / "dist" / "a.js").write_text("made")
    (at / "a.pyc").write_text("made")
    assert f"finished: {at} (branch b-one stays)" in _run(capsys) and at.exists()
    assert f"removed: {at}" in _run(capsys, "--remove") and not at.exists()
    row = json.loads(worktrees.LOG.read_text())
    assert row["branch"] == "b-one" and row["head"] == _git(game.root, "rev-parse", "b-one")
    assert _run(capsys, "--remove") == "no finished worktrees\n"


def _untracked(game, at, monkeypatch):
    (at / "new").write_text("mine")


def _edited(game, at, monkeypatch):
    (at / ".gitignore").write_text("mine")


def _notes(game, at, monkeypatch):
    (at / "notes").mkdir()
    (at / "notes" / "a.md").write_text("the only copy")


def _own_commit(game, at, monkeypatch):
    game.commit(at)


def _open_request(game, at, monkeypatch):
    game.pr("b-one", "OPEN", _git(at, "rev-parse", "HEAD"))


def _closed_request(game, at, monkeypatch):
    game.pr("b-one", "CLOSED", game.commit(at))


def _more_after_the_merge(game, at, monkeypatch):
    game.pr("b-one", "MERGED", game.commit(at))
    game.commit(at, "one more")


def _new(game, at, monkeypatch):
    game.age(at, 0.5)


def _locked(game, at, monkeypatch):
    _git(game.root, "worktree", "lock", str(at))


def _timer(game, at, monkeypatch):
    worktrees.UNITS.mkdir()
    (worktrees.UNITS / "x.service").write_text(
        f"[Service]\nExecStart=%h/{at.name}/run\n")


def _process(game, at, monkeypatch):
    (at / "node_modules").mkdir()
    monkeypatch.chdir(at / "node_modules")


def _no_answer(game, at, monkeypatch):
    game.prs.unlink()


def _no_origin(game, at, monkeypatch):
    _git(game.root, "update-ref", "-d", "refs/remotes/origin/main")


@pytest.mark.parametrize("change,why", [
    (_untracked, "changed or untracked"), (_edited, "changed or untracked"),
    (_notes, "only copy: notes/"), (_own_commit, "1 commits are not on"),
    (_open_request, "is open"), (_closed_request, "1 commits are not on"),
    (_more_after_the_merge, "2 commits are not on"), (_new, "in the last day"),
    (_locked, "locked"), (_timer, "a timer or service"), (_process, "a process sits in it"),
    (_no_answer, "gh pr failed"), (_no_origin, "git cherry failed")])
def test_every_doubt_keeps_it(game, capsys, monkeypatch, change, why):
    at = game.add()
    change(game, at, monkeypatch)
    out = _run(capsys, "--remove", "--all")
    assert f"kept: {at}: " in out and why in out and at.exists()


def test_the_others_that_stay(game, capsys):
    kept = [game.add("mates-qwen-0"), game.add("base", 2, "--detach")]
    assert "no finished worktrees" in _run(capsys, "--remove") and all(k.exists() for k in kept)


def test_work_that_was_merged_another_way_counts_as_shipped(game, capsys):
    squashed, picked = game.add("squashed"), game.add("picked")
    game.pr("b-squashed", "MERGED", game.commit(squashed))
    _git(game.root, "commit", "-q", "--allow-empty", "-m", "other work")
    _git(game.root, "cherry-pick", game.commit(picked, "pick"))
    _git(game.root, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert _run(capsys, "--remove").count("removed: ") == 2


def test_a_private_folder_is_not_looked_at_and_a_link_to_a_repo_not_twice(game, w, capsys):
    game.add()
    (w.src / "again").symlink_to("game")
    assert _run(capsys).count("finished: ") == 1
    (w.home / ".config" / "mates").mkdir(parents=True, exist_ok=True)
    (w.home / ".config" / "mates" / "private").write_text("~/src/game\n")
    assert _run(capsys) == "no finished worktrees\n"


def test_the_nightly_run_removes_them_and_never_stops_the_rest(game, capsys, monkeypatch):
    at = game.add()
    worktrees.nightly()
    assert not at.exists() and "worktrees: removed: " in capsys.readouterr().out
    monkeypatch.setattr(worktrees, "repos", lambda: 1 / 0)
    worktrees.nightly()
    assert "division by zero" in capsys.readouterr().err
