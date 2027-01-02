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
ASKS = "\x1b[2J Trust this repository?\r\n /x\r\n No, exit"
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
    code, out, err = _run(capsys, "cloud", "start", "--label", "t", "run the 'sims' $HOME")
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
    assert _run(capsys, "cloud", "start", "--label", "t", "run it")[0] == 0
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
    code, _, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
    assert code == 2 and why in err and not box.asked()


def test_a_chats_own_work_starts_none_past_the_pace_line(box, capsys):
    box.own("game", "tidy")
    box.usage(used=90)
    code, _, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
    assert code == 2 and "may not go on" in err and not box.asked()


@pytest.mark.parametrize("said, why", [
    ("", "claude said"),
    ("Error: no \x1b[1mlogin\x1b[0m", "no login")])
def test_a_start_that_fails_says_why_and_is_not_listed(box, capsys, said, why):
    box.script("claude", said, 1)
    code, _, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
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
    code, _, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
    assert code == 2 and "only from a Claude session" in err and not box.asked()
    assert _run(capsys, "cloud")[0] == 0


def _claude(box, body):
    """A `claude` that notes the folder and the brief of every call, then runs `body`."""
    exe = box.root.parents[1] / "calls"
    _claude.calls = lambda: [c.split("\0")[:2] for c in exe.read_text().split("\1")[:-1]]
    path = next(p for p in os.environ["PATH"].split(":") if p.endswith("fakebin"))
    with open(f"{path}/claude", "w") as f:
        f.write(f'#!/bin/bash\nprintf "%s\\0%s\\0\\1" "$PWD" "$4" >> {exe}\n{body}\n')


@pytest.fixture
def public(box):
    box.script("gh", json.dumps({"visibility": "PUBLIC", "viewerPermission": "READ"}))
    return box


def test_an_untrusted_public_repo_is_cloned_by_a_box_that_starts_in_mates(public, capsys):
    _claude(public, f"[ $PWD = {cloud.MATES} ] && echo 'Created cloud session: X' && "
                    f"echo session_7 && exit\nprintf '%b' {ASKS!r}; exec sleep 60")
    t = time.time()
    code, out, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
    assert time.time() - t < 20, "the question is answered at once, not waited for"
    assert code == 0 and "which only Wai can change: the box clones o/game itself" in out, err
    (first, _), (at, brief) = _claude.calls()
    assert first == str(public.root) and at == str(cloud.MATES)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=public.root, capture_output=True,
                          text=True).stdout.strip()
    assert f"git clone https://github.com/o/game.git ~/work && cd ~/work && git checkout {head}" \
        in brief and "run it" in brief and "Push nothing" in brief
    assert [r["root"] for r in cloud.boxes()] == [str(public.root)]


def test_an_untrusted_private_repo_is_refused(box, capsys):
    _claude(box, f"printf '%b' {ASKS!r}; exec sleep 60")
    code, _, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
    assert code == 1 and "does not trust" in err and "only if it is public" in err
    assert len(_claude.calls()) == 1 and not cloud.boxes()


def test_a_commit_that_only_the_fork_holds_is_cloned_from_the_fork(public, capsys):
    _git(public.root, "commit", "-q", "--allow-empty", "-m", "b")
    _git(public.root, "remote", "add", "fork", "git@github.com:wai/game.git")
    _git(public.root, "update-ref", "refs/remotes/fork/main", "HEAD")
    code, out, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
    assert code == 0 and "clones wai/game itself" in out, err
    assert public.got()[0] == str(cloud.MATES) and "github.com/wai/game.git" in public.got()[-1]
    assert cloud.boxes()[0]["push"] is False


def test_a_box_that_answers_late_is_listed_all_the_same(box, capsys, monkeypatch):
    monkeypatch.setattr(cloud, "START_S", 1)
    _claude(box, f"echo Uploading; while [ ! -e {box.home}/go ]; do sleep 0.1; done; "
                 "echo 'Created cloud session: Late one'; echo session_9z; sleep 1")
    code, _, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
    assert code == 1 and "Start no second one" in err and "Uploading" in err
    out = _run(capsys, "cloud")[1]
    assert "not named yet" in out and "Uploading" in out
    (box.home / "go").touch()
    end = time.time() + 10
    while "Late one (game" not in out and time.time() < end:
        time.sleep(0.1)
        out = _run(capsys, "cloud")[1]
    assert "Late one (game" in out and "session_9z" in out


def test_a_late_start_that_ends_without_a_box_is_named_as_that(box, capsys, monkeypatch):
    monkeypatch.setattr(cloud, "START_S", 1)
    _claude(box, "sleep 2; echo upload refused; exit 1")
    assert _run(capsys, "cloud", "start", "--label", "t", "run it")[0] == 1
    end, out = time.time() + 10, ""
    while "no box (game" not in out and time.time() < end:
        time.sleep(0.2)
        out = _run(capsys, "cloud")[1]
    assert "claude ended without one, and said: upload refused" in out


def test_a_chat_sees_the_box_it_started_from_another_repo(box, capsys, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "11111111-1111-4111-8111-111111111111")
    assert _run(capsys, "cloud", "start", "--label", "t", "run it")[0] == 0
    monkeypatch.setattr(cli, "_lead_root", lambda: str(box.src / "app"))
    assert "session_01Ab" in _run(capsys, "cloud")[1]
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "22222222-2222-4222-8222-222222222222")
    assert "session_01Ab" not in _run(capsys, "cloud")[1]


def test_own_work_is_placed_by_the_chats_project_not_by_the_folder_it_starts_from(
        box, capsys, monkeypatch):
    box.plan(pie=[("app", 1)])
    box.usage(used=10)
    box.own("app", "tidy")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", box.sid("app"))
    box.chat("app")
    code, _, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
    assert code == 0, err


def test_the_retro_reads_which_boxes_were_started_that_day(box, capsys):
    assert _run(capsys, "cloud", "start", "--label", "t", "run the sims")[0] == 0
    at = time.gmtime(cloud.boxes()[0]["at"])
    (line,) = cloud.boxends.day_lines(time.strftime("%Y-%m-%d", at))
    assert line == f"{time.strftime('%H:%M', at)} game: t: run the sims (no end seen)"
    assert cloud.boxends.day_lines("2026-11-19") == []
