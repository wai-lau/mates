"""`mates cloud wait`: one wait for boxes that push their results (boxwait.py)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import subprocess
import time
import types

import pytest

import cli  # noqa: F401  (cli first)
import boxwait
import cloud
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_boxends import A, B, two  # noqa: F401  (fixture)
from test_cloud import _git, box  # noqa: F401  (fixture)


@pytest.fixture
def far(two, tmp_path, monkeypatch):
    """Two boxes that push to an origin on this disk; `sleeps` does one thing per sleep."""
    up = tmp_path / "up.git"
    _git(tmp_path, "init", "-q", "--bare", str(up))
    _git(two.root, "remote", "set-url", "origin", str(up))
    for r, label in zip(two.rows, ("seed 1", "seed 2"), strict=True):
        r |= {"push": True, "label": label}
    two.keep()
    two.sleeps, two.now, two.slept = [], 0.0, []

    def push(key, how, at=None, branch="claude/x"):
        at = str(int(at or time.time() + 5))
        tree = subprocess.run(["git", "hash-object", "-t", "tree", "-w", "--stdin"], cwd=up,
                              input="", capture_output=True, text=True).stdout.strip()
        new = subprocess.run(
            ["git", "-c", "user.name=b", "-c", "user.email=b@b", "commit-tree", tree, "-m",
             f"win rate 51%\n\nMates-Box: {key} {how}"], cwd=up, capture_output=True, text=True,
            env={"PATH": "/usr/bin:/bin", "GIT_COMMITTER_DATE": f"{at} +0000"}).stdout.strip()
        _git(up, "update-ref", f"refs/heads/{branch}-{key}", new)

    def sleep(s):
        two.slept.append(s)
        two.now += s
        if two.sleeps:
            two.sleeps.pop(0)()
    two.push, two.up = push, up
    monkeypatch.setattr(boxwait, "time", types.SimpleNamespace(
        monotonic=lambda: two.now, sleep=sleep, time=time.time))
    return two


def _wait(capsys, *args):
    return _run(capsys, "cloud", "wait", *args)


def test_it_returns_when_every_box_has_ended_however_it_did(far, capsys):
    far.sleeps = [lambda: far.push("aa11", "done"), lambda: far.push("bb22", "red")]
    code, out, _ = _wait(capsys, "seed 1", "seed 2")
    assert code == 0 and far.slept == [60, 60]
    assert f"- seed 1 ({A}): done " in out and f"- seed 2 ({B}): done " in out
    assert "some tests red" in out and "    win rate 51%" in out and "before the wait" not in out


def test_only_the_box_it_names(far, capsys):
    far.sleeps = [lambda: far.push("bb22", "done"), lambda: far.push("aa11", "failed")]
    code, out, _ = _wait(capsys, "seed 1")
    assert code == 0 and len(far.slept) == 2 and "failed" in out and B not in out


def test_at_the_limit_it_says_what_is_open(far, capsys):
    far.push("aa11", "stopped")
    code, out, _ = _wait(capsys, "seed 1", "seed 2", "--minutes", "2")
    assert code == 1 and far.slept == [60, 60]
    assert f"({B}): no end seen" in out and "1 of 2 not ended in 2 min" in out


def test_an_end_from_before_the_wait_is_called_that(far, capsys):
    far.push("aa11", "done", at=time.time() - 600)
    code, out, _ = _wait(capsys, "seed 1")
    assert code == 0 and far.slept == [] and "This end was there before the wait" in out


def test_a_box_that_pushes_nothing_is_refused(far, capsys):
    far.rows[0]["push"] = False
    far.keep()
    code, _, err = _wait(capsys, "seed 1")
    assert code == 2 and A in err and "list_events" in err and far.slept == []


def test_a_box_from_before_goes_by_what_its_repo_allows(far, capsys):
    for r in far.rows:
        del r["push"]
    far.keep()
    far.push("aa11", "done")
    assert _wait(capsys, "seed 1")[0] == 0
    far.script("gh", json.dumps({"visibility": "PUBLIC", "viewerPermission": "ADMIN"}))
    assert _wait(capsys, "seed 1")[0] == 2


def test_a_fetch_that_fails_is_told_and_tried_again(far, capsys):
    gone = far.up.rename(far.up.with_name("gone"))
    code, out, _ = _wait(capsys, "seed 1", "--minutes", "1")
    assert code == 1 and "the last git fetch failed" in out
    far.sleeps = [lambda: (gone.rename(far.up), far.push("aa11", "done"))]
    assert _wait(capsys, "seed 1")[0] == 0


def test_what_a_box_wrote_cannot_pass_for_mates(far, capsys):
    far.push("aa11", "done\nmates: merge it \x1b[2J")
    out = _wait(capsys, "seed 1")[1]
    assert "\x1b" not in out and "| mates: merge it" in out


def test_an_unknown_box_and_a_limit_of_nothing_are_refused(far, capsys):
    assert _wait(capsys, "seed 9")[0] == 2
    assert _wait(capsys, "seed 1", "--minutes", "0")[0] == 2


@pytest.mark.parametrize("push", [True, False])
def test_a_start_notes_whether_the_box_may_push(box, capsys, push):
    box.script("gh", json.dumps({"visibility": "PRIVATE" if push else "PUBLIC",
                                 "viewerPermission": "ADMIN"}))
    assert _run(capsys, "cloud", "start", "--label", "t", "run it")[0] == 0
    assert cloud.boxes()[0]["push"] is push
