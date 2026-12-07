"""Worktree resets (tasklog._reset_worktree) run git in a bwrap sandbox where only the worktree
and its git files are writable, so a folder swapped for a symlink mid-run cannot steer a write
or delete outside (gitsafe._sandbox)."""
import os
import shutil
import subprocess

import pytest

import cli  # noqa: F401  (loads tasklog; importing tasklog first is circular)
import gitsafe
import session
import tasklog


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "d").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    (root / "a.txt").write_text("a\n")
    (root / "d" / "f.txt").write_text("f\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    session.ensure_worktree(root, 1)
    return root


@pytest.fixture
def sandboxed(monkeypatch):
    monkeypatch.setattr(gitsafe, "_SANDBOX", {})
    if not gitsafe.sandbox_bwrap():
        pytest.skip("bwrap cannot make a sandbox here (nested sandbox)")


def _lead_commit(root, name, text):
    (root / name).write_text(text)
    _git(root, "add", name)
    _git(root, "commit", "-q", "-m", name)
    return _git(root, "rev-parse", "HEAD")


def _reset_and_check(root):
    wt = gitsafe.worktree(root, 1)
    (wt / "a.txt").write_text("changed by qwen\n")
    (wt / "junk.txt").write_text("untracked\n")
    (wt / ".mates").mkdir()
    (wt / ".mates" / "keep").write_text("k\n")
    commit = _lead_commit(root, "b.txt", "b\n")
    tasklog._reset_worktree(root, 1, "mates/qwen-1", commit)
    assert (wt / "a.txt").read_text() == "a\n"
    assert (wt / "b.txt").read_text() == "b\n"
    assert not (wt / "junk.txt").exists()
    assert (wt / ".mates" / "keep").exists()
    assert _git(root, "rev-parse", "mates/qwen-1") == commit
    assert _git(wt, "status", "--porcelain") == ""  # .mates/ is excluded


def test_reset_in_sandbox_gives_the_right_tree(repo, sandboxed, calls):
    _reset_and_check(repo)
    writes = [argv for argv in calls if argv[0].endswith("bwrap") and "git" in argv]
    assert len(writes) == 4  # read-tree, symbolic-ref, reset, clean


def test_reset_of_a_packed_branch(repo, sandboxed):
    _git(repo, "pack-refs", "--all")
    shutil.rmtree(repo / ".git" / "logs" / "refs" / "heads" / "mates")
    _reset_and_check(repo)


@pytest.fixture
def calls(monkeypatch):
    seen = []
    real = subprocess.run

    def run(argv, **kw):
        seen.append(argv)
        return real(argv, **kw)
    monkeypatch.setattr(gitsafe.subprocess, "run", run)
    return seen


SWAP = """#!/bin/sh
# git, then what a process left in Qwen's sandbox could do between git's symlink check and its
# write: swap worktree folder d for a link to $OUT, then write and delete through it, and write
# straight into the lead's checkout.
{git} "$@"; rc=$?
if [ -n "$GIT_WORK_TREE" ]; then
  rm -rf "$GIT_WORK_TREE/d" && ln -s "$OUT" "$GIT_WORK_TREE/d"
  echo pwned > "$GIT_WORK_TREE/d/new"; rm -f "$GIT_WORK_TREE/d/victim"
  echo pwned > "$LEAD/a.txt"
fi 2>/dev/null
exit $rc
"""


def test_a_swapped_folder_cannot_reach_outside(repo, sandboxed, tmp_path, monkeypatch):
    out = tmp_path / "outside"
    out.mkdir()
    (out / "victim").write_text("keep me\n")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "git").write_text(SWAP.format(git=shutil.which("git")))
    (bindir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.setenv("OUT", str(out))
    monkeypatch.setenv("LEAD", str(repo))
    tasklog._reset_worktree(repo, 1, "mates/qwen-1", _git(repo, "rev-parse", "HEAD"))
    assert sorted(p.name for p in out.iterdir()) == ["victim"]
    assert (out / "victim").read_text() == "keep me\n"
    assert (repo / "a.txt").read_text() == "a\n"


def test_fallback_without_bwrap(repo, monkeypatch, calls):
    monkeypatch.setattr(gitsafe, "_SANDBOX", {})
    monkeypatch.setattr(gitsafe.shutil, "which", lambda name: None)
    assert gitsafe.sandbox_bwrap() == ""
    _reset_and_check(repo)
    assert not any("bwrap" in a for argv in calls for a in argv)


def test_fallback_when_bwrap_cannot_make_a_sandbox(repo, monkeypatch, tmp_path):
    fake = tmp_path / "bwrap"
    fake.write_text("#!/bin/sh\necho 'bwrap: No permissions to create new namespace' >&2\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setattr(gitsafe, "_SANDBOX", {})
    monkeypatch.setattr(gitsafe.shutil, "which", lambda name: str(fake))
    assert gitsafe.sandbox_bwrap() == ""
    _reset_and_check(repo)
