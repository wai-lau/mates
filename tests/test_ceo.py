"""The Envoy, in ~/src: its overview of the chats (mates chats), opening one (mates open) and
its launch."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import os
import socket
import subprocess
import time
import types
from pathlib import Path

import pytest

import away
import cli  # first: the command modules import it back
import ceo
import chats
import layout
import session
import watch
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)


def test_the_overview_names_each_chat_its_state_words_and_what_waits(w, capsys):
    w.chat("alpha", "**Shipped** the fix.\n| a | b |\n|---|---|", "busy")
    w.chat("deep/beta", "Waiting on a yes.", "waiting", waitingFor="dialog open")
    w.doc(
        "alpha",
        "# A\n\n## Open\n\n**1. Which colour?** Long text.\n\n## Offers\n\nNone.\n\n"
        "## Your checks\n\n**SOX-12. Look at it.**\n\n**NEW. Not numbered yet?**\n",
    )
    (w.home / ".claude" / "open-items-pages.json").write_text(
        json.dumps({str(w.src / "alpha"): {"url": "https://example.test/a"}})
    )
    rc, out, _ = _run(capsys, "chats")
    assert rc == 0 and "2 chats running" in out
    assert (
        f"alpha  pid {os.getpid()}  alpha\n  working, for 10 min\n  last said: Shipped the fix.\n"
        in out
    )
    assert "waits on Wai: 1 (Open): Which colour? Long text." in out
    assert "waits on Wai: SOX-12 (Your checks): Look at it." in out
    assert "waits on Wai: NEW (Your checks): Not numbered yet?" in out
    assert "example.test" not in out  # no link to a project's page (owner rule, 2026-12-31)
    assert "deep/beta\n  WAITING FOR WAI in its pane (dialog open)" in out


def test_the_overview_names_finished_tasks_left_in_a_doc(w, capsys):
    w.chat("alpha")
    w.doc("alpha", "# A\n\n## In progress\n\n| Disk | Done. |\n")
    assert "finished" not in _run(capsys, "chats")[1]  # the owner's script is not there
    (w.home / ".claude" / "open_items.py").write_text(
        "import sys\nassert sys.argv[1] == 'finished' and 'Disk' in open(sys.argv[2]).read()\n"
        "print('Disk')\n")
    assert "  finished, but still in its list of work: Disk\n" in _run(capsys, "chats")[1]


def test_a_chat_goes_by_its_three_letters_too(w, capsys):
    w.chat("alpha/sub")
    (w.src / "gamma").mkdir()
    (w.home / ".claude" / "issue-keys.json").write_text(json.dumps({
        "CEO": {"dir": str(w.src)}, "DOT": {"dir": str(w.home)},
        "GAM": {"dir": str(w.src / "gamma")},
        "ALF": {"dir": str(w.src / "alpha"), "was": ["OLD"]}}))
    assert "sub (ALF)  pid" in _run(capsys, "chats")[1]
    for name in ("ALF", "alf", "sub", str(os.getpid())):
        assert "1 of the chats running" in _run(capsys, "chats", name)[1]
    assert chats._resolve("gam") == w.src / "gamma"
    assert chats._code(str(w.src / "plain")) == ""
    assert chats._resolve("OLD") == w.src / "alpha"
    (w.home / ".claude" / "issue-keys.json").unlink()
    assert chats._code(str(w.src / "gamma")) == ""


def test_only_live_interactive_chats_below_src_count(w, capsys):
    w.chat("alpha")
    w.chat("dead", procStart="1")
    w.chat("worker", kind="bg")
    w.chat("outside", cwd=str(w.home))
    w.chat("self", cwd=str(w.src))
    assert [Path(r["cwd"]).name for r in chats.live()] == ["alpha"]


def test_a_private_folder_shows_its_state_and_nothing_it_holds(w, capsys):
    w.chat("vault/inner", "SECRETWORD", "busy")
    w.doc("vault/inner", "## Open\n\n**1. SECRETWORD?**\n")
    w.config("private", "# local\n~/src/vault\n")
    _, out, _ = _run(capsys, "chats")
    assert "inner" in out and "working" in out and "SECRETWORD" not in out
    snap = watch.snapshot(time.time(), {})
    assert "SECRETWORD" not in json.dumps(snap)


def _reply(ago, model="claude-opus-5-6", **kw):
    """One reply of 200k tokens, `ago` seconds old."""
    at = time.strftime("%Y-%m-%dT%H:%M:%S.123Z", time.gmtime(time.time() - ago))
    usage = {"input_tokens": 2, "cache_read_input_tokens": 189_998,
             "cache_creation_input_tokens": 8000, "output_tokens": 2000}
    return {"type": "assistant", "timestamp": at, **kw,
            "message": {"model": model, "usage": usage,
                        "content": [{"type": "text", "text": "Ok."}]}}


def _with(w, folder, *rows, **kw):
    w.chat(folder, said="", **kw)
    w.say(folder).write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_an_idle_chat_shows_what_a_message_to_it_costs(w, capsys):
    _with(w, "cold", _reply(3700))
    _with(w, "warm", _reply(600))
    _with(w, "awake", _reply(3700), status="busy")
    _with(w, "small", _reply(3700, model="claude-haiku-5-5"))
    _with(w, "unknown", _reply(3700, model="<synthetic>"), {"type": "user"})
    _with(w, "helper", _reply(3700), _reply(60, isSidechain=True))  # a subagent keeps nothing warm
    w.config("private", str(w.src / "secret"))
    _with(w, "secret", _reply(3700))
    _, out, _ = _run(capsys, "chats")
    part = {p.split()[0]: p for p in out.split("\n\n")[1:]}
    cold = "a message costs $1.60: it sends all 200k tokens again"
    assert cold in part["cold"] and cold in part["helper"]
    until = time.strftime("%H:%M", time.localtime(time.time() + 3000))
    assert f"a message costs $0.04 until {until}, then $1.60 (200k tokens)" in part["warm"]
    assert not [n for n in ("awake", "small", "unknown", "secret") if "costs" in part[n]]


def test_a_chats_words_reach_the_terminal_as_one_plain_line(w, capsys):
    w.chat("alpha", "one\x1b[2J\x07\ntwo " + "x" * 500)
    w.say("alpha", "a subagent's words", isSidechain=True)
    _, out, _ = _run(capsys, "chats")
    line = next(x for x in out.splitlines() if "last said:" in x)
    assert (
        "\x1b" not in out and "one [2J two xxx" in line and line.endswith("...") and len(line) < 270
    )


def test_chats_that_are_not_running_are_listed_with_what_waits(w, capsys):
    w.doc("old", "## Offers\n\n**1. Do the thing.**\n")
    session.save(str(w.src / "old"), session.new_state(w.src / "old"))
    session.save(str(w.src / "gone"), session.new_state(w.src / "gone"))
    _, out, _ = _run(capsys, "chats")
    assert (
        "Not running" in out
        and "\n  old, last used 0 min ago\n    waits on Wai: 1 (Offers): Do the thing." in out
    )
    assert "gone" not in out


@pytest.fixture
def tmux(w, monkeypatch, private_dir):
    """A new window brings up alpha's chat; `calls.then` are the later states of its record, one a
    second. The clock runs only while mates sleeps."""
    class Calls(list):
        then = ()
    calls, clock = Calls(), [time.time()]
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(private_dir / "s"))
    calls.up = {"name": "mates alpha", "messagingSocketPath": str(private_dir / "s")}

    def sleep(s):
        clock[0] += s
        if calls.then:
            w.chat("alpha", **{**calls.up, **calls.then[0]})
            calls.then = calls.then[1:]

    monkeypatch.setattr(chats, "time", types.SimpleNamespace(
        time=lambda: clock[0], sleep=sleep, strftime=time.strftime, localtime=time.localtime))

    def fake(*args):
        calls.append(args)
        if args[0] == "new-window":
            w.chat("alpha", **calls.up)
        return subprocess.CompletedProcess(args, 0, "main\n" if args[0] == "display" else "7\n", "")

    monkeypatch.setattr(layout, "_tmux", fake)
    monkeypatch.setenv("TMUX_PANE", "%1")
    return calls


def test_open_starts_the_folders_chat_in_a_new_window_and_names_it(w, tmux, capsys):
    (w.src / "alpha").mkdir()
    rc, out, _ = _run(capsys, "open", "alpha")
    assert rc == 0 and "opened 'mates alpha'" in out and "tmux window 7" in out
    assert tmux[-1][-3:] == ("-c", str(w.src / "alpha"), "exec zsh -ic claude") and "-d" in tmux[-1]


def test_open_prints_the_name_a_resumed_chat_ends_up_with(w, tmux, capsys):
    (w.src / "alpha").mkdir()
    tmux.then = [{}] * 5 + [{"name": "Sound work"}]
    rc, out, _ = _run(capsys, "open", "alpha")
    assert rc == 0 and "opened 'Sound work'" in out and "mates alpha" not in out


def test_open_waits_until_the_chat_takes_messages(w, tmux, capsys):
    (w.src / "alpha").mkdir()
    up = dict(tmux.up)
    tmux.up["messagingSocketPath"] = "/nowhere/s"
    tmux.then = [{}] * 30 + [{**up, "status": "busy"}]
    assert _run(capsys, "open", "alpha")[0] == 0 and not tmux.then


@pytest.mark.parametrize("late, says", [
    ({"messagingSocketPath": "/nowhere/s"}, "takes no messages after 90 s"),
    ({"status": "waiting", "waitingFor": "dialog open"},
     "WAITING FOR WAI in its pane (dialog open)"),
])
def test_open_says_when_the_chat_cannot_be_messaged(w, tmux, capsys, late, says):
    (w.src / "alpha").mkdir()
    tmux.up.update(late)
    rc, out, _ = _run(capsys, "open", "alpha")
    assert rc == 1 and "opened 'mates alpha'" in out and says in out


@pytest.mark.parametrize(
    "name, why",
    [
        ("nope", "no folder"),
        (".", "not a folder inside"),
        ("..", "not a folder inside"),
        ("alpha/.claude/worktrees/mates-qwen-1", "worker's worktree"),
    ],
)
def test_open_refuses_what_is_no_project(w, tmux, capsys, name, why):
    (w.src / "alpha/.claude/worktrees/mates-qwen-1").mkdir(parents=True)
    rc, _, err = _run(capsys, "open", name)
    assert rc == 2 and why in err and not tmux


def test_open_refuses_a_second_chat_in_a_folder(w, tmux, capsys):
    w.chat("beta")
    rc, _, err = _run(capsys, "open", "beta")
    assert rc == 2 and "already has a chat, 'beta'" in err and not tmux


def test_open_finds_a_project_by_its_last_name(w):
    (w.src / "deep/beta").mkdir(parents=True)
    session.save(str(w.src / "deep/beta"), session.new_state(w.src / "deep/beta"))
    assert chats._resolve("Beta") == w.src / "deep/beta"


def test_the_ceo_runs_no_repo_command(w, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("MATES_ROOT", str(w.src))
    for cmd in ("add", "send", "merge", "start", "log-route"):
        rc, _, err = _run(capsys, cmd)
        assert rc == 2 and "message that repo's chat" in err
    assert _run(capsys, "check", "--help")[0] == 0
    monkeypatch.delenv("MATES_ROOT")
    monkeypatch.chdir(w.src)
    assert "message that repo's chat" in _run(capsys, "add")[2]


def test_src_that_is_a_repo_gets_a_lead_as_before(w):
    assert ceo.is_root(w.src) and not ceo.is_root(w.home)
    (w.src / ".git").mkdir()
    assert not ceo.is_root(w.src)


def test_launch_in_src_starts_the_ceo_and_brings_its_talk_back(w, monkeypatch, capfdbinary):
    monkeypatch.setenv("TMUX_PANE", "%1")
    monkeypatch.setattr(layout, "_tmux", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(session, "tag_pane", lambda *a: None)
    monkeypatch.chdir(w.src)
    monkeypatch.setattr(ceo, "up_s", lambda: 86400)

    def launch(*args):
        assert cli.main(["launch", *args]) == 0
        return [a.decode() for a in capfdbinary.readouterr().out.split(b"\0")]

    argv = launch()
    assert "MATES_CEO=1" in argv and "MATES_LEAD=1" not in argv and f"MATES_ROOT={w.src}" in argv
    assert argv[argv.index("-n") + 1] == "The Envoy" and argv[-3:] == ["--", ceo.FIRST, ""]
    given = json.loads(argv[argv.index("--settings") + 1])
    assert given["hooks"] == away.settings()["hooks"]  # and not the reminder to log
    prompt = argv[argv.index("--append-system-prompt") + 1]
    assert prompt.startswith("# You are The Envoy") and "mates lead\n" not in prompt[:40]
    sid = argv[argv.index("--session-id") + 1]
    p = session.PROJECTS_DIR / session.repo_key(w.src) / f"{sid}.jsonl"
    p.parent.mkdir(parents=True)
    old = p.with_name("0" * 36 + ".jsonl")
    # the owner renamed the session: an older one still has the other name
    for new_name, old_name in (("CEO", "The Envoy"), ("The Envoy", "CEO")):
        old.write_text(f'{{"type":"custom-title","customTitle":"{old_name}"}}\n')
        os.utime(old, (1, 1))
        p.write_text(f'{{"type":"custom-title","customTitle":"{new_name}"}}\n')
        state = session.load(w.src)
        session.save(w.src, {**state, "claude_title": old_name, "claude_session": None})
        again = launch("--lead-only")
        assert again[again.index("--resume") + 1] == sid and ceo.FIRST in again
        assert again[again.index("-n") + 1] == "The Envoy"  # a restart gives the name back
    assert ceo.FIRST not in launch("--", "hello")
    monkeypatch.setattr(ceo, "up_s", lambda: 30)  # the computer has just started: once a boot
    assert ceo.BOOT not in launch("--", "hello")
    first = launch("--lead-only")
    assert first[-3:] == ["--", ceo.BOOT, ""] and ceo.FIRST not in first
    assert launch("--lead-only")[-3:] == ["--", ceo.FIRST, ""]
    monkeypatch.setenv("MATES_RELAUNCH", "1")  # bin/mates adds its own note
    assert "--" not in launch("--lead-only")
    assert "--session-id" in launch("--fresh")
