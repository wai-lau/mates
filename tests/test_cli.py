"""Launch plans, `mates start`, the pane wrapper and the open and refused commands."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import contextlib
import json
import os
import sqlite3
import subprocess
import time
import uuid
from pathlib import Path

import pytest

import cli
import launch
import layout
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import _after, _q, _repo, _root, _stub_tmux, _wt
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


def _oc_db(tmp_path, rows):
    db = sqlite3.connect(tmp_path / "oc" / "opencode.db")
    db.execute("CREATE TABLE session (id text PRIMARY KEY, project_id text NOT NULL, parent_id text, "
               "directory text NOT NULL, title text NOT NULL, time_created integer NOT NULL, "
               "time_updated integer NOT NULL)")
    for sid, directory in rows:
        db.execute("INSERT INTO session VALUES (?, 'p', NULL, ?, 't', 1, 1)", (sid, directory))
    db.commit()
    db.close()


def _transcript(root, sid, title):
    d = session.PROJECTS_DIR / session.repo_key(root)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{sid}.jsonl").write_text(json.dumps({"type": "custom-title", "customTitle": title}) + "\n")


def test_launch_plan_fresh(tmp_path):
    root = _root(tmp_path)
    plan = cli.launch_plan(None, root, False, [])
    argv = plan["claude_argv"]
    assert argv[:7] == ["env", "-u", "ANTHROPIC_API_KEY", "MATES_LEAD=1", f"MATES_ROOT={root}", "MIMALLOC_PURGE_HOLES=0", "claude"]
    sid = _after(argv, "--session-id")
    assert str(uuid.UUID(sid)) == sid
    assert _after(argv, "-n") == "mates r"
    assert "--resume" not in argv
    prompt = _after(argv, "--append-system-prompt")
    assert "[from Claude]" in prompt and not prompt.endswith("\n")
    assert plan["qwens"] == []  # no Qwen pane until the lead runs mates add
    assert plan["warnings"] == []
    st = plan["state"]
    assert st["claude_session"] == sid
    assert st["qwens"] == []


def test_fresh_closes_every_entry(tmp_path):
    root = _root(tmp_path)
    old = session.new_state(root)
    old["claude_session"] = "old-sid"
    _transcript(root, "old-sid", "mates r")
    old["qwens"] = [_q(root, 1, opencode_session="ses_1", task={"id": "t"}), _q(root, 2),
                    _q(root, 3, opencode_session="ses_3", task={"id": "u"})]
    plan = cli.launch_plan(old, root, True, [])
    assert _after(plan["claude_argv"], "--session-id") != "old-sid"
    assert plan["qwens"] == []  # an open task does not bring its pane back on --fresh
    st = {q["n"]: (q["closed"], q["opencode_session"], q["task"]) for q in plan["state"]["qwens"]}
    assert st == {1: (True, None, None), 2: (True, None, None), 3: (True, None, None)}
    # the input is not changed
    assert old["qwens"][1]["closed"] is False and old["qwens"][0]["task"] == {"id": "t"}


def test_launch_plan_restore(tmp_path):
    root = _root(tmp_path)
    _transcript(root, "sid-1", "mates r")
    _oc_db(tmp_path, [("ses_1", _wt(root, 1)), ("ses_3", _wt(root, 3))])
    old = session.new_state(root)
    old["claude_session"] = "sid-1"
    old["widths"] = [{"pane": "lead", "pct": 50}, {"pane": 3, "pct": 25}, {"pane": 1, "pct": 25}]
    old["qwens"] = [_q(root, 1, opencode_session="ses_1", task={"id": "t1"}),
                    _q(root, 2, closed=True),
                    _q(root, 3, opencode_session="ses_3", task={"id": "t3"})]
    plan = cli.launch_plan(old, root, False, [])
    argv = plan["claude_argv"]
    assert _after(argv, "--resume") == "sid-1" and "--session-id" not in argv
    assert [q["n"] for q in plan["qwens"]] == [3, 1]  # the saved left-to-right order
    assert plan["qwens"][0]["cmd"].count("-s ses_3") == 1 and "-s ses_1" in plan["qwens"][1]["cmd"]
    assert plan["warnings"] == []
    by_n = {q["n"]: q for q in plan["state"]["qwens"]}
    assert by_n[2]["closed"] and not by_n[1]["closed"] and not by_n[3]["closed"]



def test_restore_reopens_only_the_panes_with_an_open_task(tmp_path):
    root = _root(tmp_path)
    old = session.new_state(root)
    old["qwens"] = [_q(root, 1), _q(root, 2, task={"id": "t2"}), _q(root, 3, closed=True),
                    _q(root, 4, task={"id": "t4"})]
    plan = cli.launch_plan(old, root, False, [])
    assert [q["n"] for q in plan["qwens"]] == [2, 4]
    st = {q["n"]: (q["closed"], q["task"]) for q in plan["state"]["qwens"]}
    assert st == {1: (True, None), 2: (False, {"id": "t2"}), 3: (True, None),
                  4: (False, {"id": "t4"})}


def test_restore_with_no_open_task_opens_no_pane(tmp_path):
    root = _root(tmp_path)
    old = session.new_state(root)
    old["qwens"] = [_q(root, 1, opencode_session="ses_1"), _q(root, 2)]
    plan = cli.launch_plan(old, root, False, [])
    assert plan["qwens"] == [] and plan["warnings"] == []
    # both closed, kept in the state for mates add
    assert [(q["n"], q["closed"]) for q in plan["state"]["qwens"]] == [(1, True), (2, True)]


def _launch(tmp_path, monkeypatch, old, *args):
    """`mates launch` in a real repo with a stub tmux; returns (tmux calls, times the model
    was warmed)."""
    root = _repo(tmp_path / "repo")
    log = _stub_tmux(tmp_path, monkeypatch)
    warmed = []
    monkeypatch.setattr(launch, "_warm", warmed.append)
    if old is not None:
        session.save(str(root), old(str(root)))
    monkeypatch.chdir(root)
    monkeypatch.setenv("TMUX_PANE", "%0")
    assert cli.main(["launch", *args]) == 0
    return log.read_text(), len(warmed)


def test_launch_logs_a_restart(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(launch.boots, "log_restart", seen.append)
    _launch(tmp_path, monkeypatch, None)
    assert seen == [str(tmp_path / "repo")]


def test_fresh_launch_opens_no_pane_and_does_not_warm(tmp_path, monkeypatch):
    calls, warmed = _launch(tmp_path, monkeypatch, None)
    assert "split-window" not in calls and "QWEN_ROOT=" not in calls and warmed == 0
    assert session.load(str(tmp_path / "repo"))["qwens"] == []


def test_restore_with_an_open_task_opens_its_pane_and_warms(tmp_path, monkeypatch):
    def old(root):
        st = session.new_state(root)
        st["qwens"] = [_q(root, 1), _q(root, 2, task={"id": "t2"})]
        return st
    calls, warmed = _launch(tmp_path, monkeypatch, old)
    splits = [c for c in calls.splitlines() if c.startswith("split-window")]
    assert len(splits) == 1 and "mates-qwen-2" in splits[0] and warmed == 1

def test_restore_prefers_newest_titled_transcript(tmp_path):
    root = _root(tmp_path)
    _transcript(root, "after-clear", "mates r")  # /clear made a new transcript with the same title
    old = session.new_state(root)
    old["claude_session"] = "before-clear"
    old["qwens"] = [_q(root, 1)]
    plan = cli.launch_plan(old, root, False, [])
    assert _after(plan["claude_argv"], "--resume") == "after-clear"
    assert plan["state"]["claude_session"] == "after-clear"


def test_restore_missing_session_fresh(tmp_path):
    root = _root(tmp_path)
    _oc_db(tmp_path, [("ses_2", _wt(root, 2))])
    old = session.new_state(root)
    old["claude_session"] = "gone-sid"
    old["qwens"] = [_q(root, 1, opencode_session="ses_gone", task={"id": "t1"}),
                    _q(root, 2, opencode_session="ses_2", task={"id": "t2"})]
    plan = cli.launch_plan(old, root, False, [])
    argv = plan["claude_argv"]
    assert "--resume" not in argv and _after(argv, "--session-id") != "gone-sid"
    cmds = {q["n"]: q["cmd"] for q in plan["qwens"]}
    assert " -s " not in cmds[1] and "-s ses_2" in cmds[2]
    assert len(plan["warnings"]) == 2
    assert any("gone-sid" in w for w in plan["warnings"])
    assert any("ses_gone" in w and "pane 1" in w for w in plan["warnings"])
    assert {q["n"]: q["opencode_session"] for q in plan["state"]["qwens"]} == {1: None, 2: "ses_2"}


def test_launch_plan_passes_claude_args(tmp_path):
    plan = cli.launch_plan(None, _root(tmp_path), False, ["--model", "x"])
    assert plan["claude_argv"][-2:] == ["--model", "x"]


def test_launch_plan_runtime_reaches_every_pane(tmp_path):
    root = _root(tmp_path)
    old = session.new_state(root)
    old["qwens"] = [_q(root, 1, task={"id": "t1"}), _q(root, 2, task={"id": "t2"})]
    plan = cli.launch_plan(old, root, False, [], runtime_dir="/srv/rt/abc")
    assert [q["n"] for q in plan["qwens"]] == [1, 2]
    assert all("QWEN_RUNTIME=/srv/rt/abc" in q["cmd"] for q in plan["qwens"])
    assert plan["state"]["runtime"] == "/srv/rt/abc"
    assert [q["runtime"] for q in plan["state"]["qwens"]] == ["/srv/rt/abc"] * 2


def test_private_md_appended_when_readable(tmp_path):
    p = tmp_path / "home" / ".claude" / "private.md"
    p.parent.mkdir(parents=True)
    p.write_text("PRIVATE-NOTE\n")
    plan = cli.launch_plan(None, _root(tmp_path), False, [])
    assert _after(plan["claude_argv"], "--append-system-prompt").endswith("PRIVATE-NOTE")


# --- any Claude session can be the lead (owner rule, 2026-11-16: Claude can start mates, whether Claude
# itself was started by mates or by hand). Claude Code sets CLAUDECODE=1 in its tools'
# environment, so lead commands run from any Claude session, not only one `mates` launched;
# `mates start` makes the session's tmux pane this repo's lead and prints the lead prompt.

def test_lead_commands_run_from_any_claude_session(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr(cli, "LOG", tmp_path / "log.jsonl")  # never the real audit log
    root = tmp_path / "r"
    root.mkdir()
    monkeypatch.setenv("MATES_ROOT", str(root))
    session.save(str(root.resolve()), session.new_state(str(root.resolve())))
    with contextlib.suppress(SystemExit):
        cli.main(["parallel", "on", "--reason", "test"])
    assert "MATES_LEAD" not in capsys.readouterr().err


def _start_world(tmp_path, monkeypatch, panes=""):
    root = _repo(tmp_path / "repo")
    tm = tmp_path / "tmux"
    (tmp_path / "panes").write_text(panes)
    tm.write_text(f"""#!/bin/sh
printf '%s\\n' "$*" >> '{tmp_path}/tmux.log'
case $1 in list-panes) cat '{tmp_path}/panes' ;; esac
exit 0
""")
    tm.chmod(0o755)
    monkeypatch.setattr(layout, "TMUX", str(tm))
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("TMUX_PANE", "%7")
    monkeypatch.setenv("MATES_ROOT", str(root))
    started = []
    monkeypatch.setattr(cli, "start_reaper", started.append)
    monkeypatch.setattr(cli, "_claude_pid", lambda: 4242)
    return root, started


def test_start_makes_a_plain_claude_session_the_lead(tmp_path, monkeypatch, capsys):
    root, started = _start_world(tmp_path, monkeypatch)
    assert cli.main(["start"]) == 0
    out = capsys.readouterr().out
    log = (tmp_path / "tmux.log").read_text()
    key = session.repo_key(str(root))
    assert f"set-option -p -t %7 @mates {key}:lead" in log and f"@mates-window {key}" in log
    assert "set-option -p -t %7 @mates-lead-pid 4242" in log  # bin/mates: live while that claude runs
    assert session.load(str(root)) is not None and started == [str(root)]
    assert "# You are the mates lead" in out and "mates add" in out


def test_start_refuses_when_another_pane_is_the_lead(tmp_path, monkeypatch, capsys):
    root, started = _start_world(tmp_path, monkeypatch)
    (tmp_path / "panes").write_text(f"%3\t{session.repo_key(str(root))}:lead\t\n")
    with pytest.raises(SystemExit) as e:
        cli.main(["start"])
    assert e.value.code != 0 and "%3" in capsys.readouterr().err and started == []


def test_start_needs_a_claude_above_it(tmp_path, monkeypatch, capsys):
    _start_world(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "_claude_pid", lambda: None)
    with pytest.raises(SystemExit):
        cli.main(["start"])
    assert "Claude Code session" in capsys.readouterr().err


def test_claude_pid_finds_this_claude():
    pid = cli._claude_pid()
    assert pid is None or Path(f"/proc/{pid}/comm").read_text().strip() == "claude"


def test_start_needs_tmux(tmp_path, monkeypatch, capsys):
    _start_world(tmp_path, monkeypatch)
    monkeypatch.delenv("TMUX_PANE")
    with pytest.raises(SystemExit):
        cli.main(["start"])
    assert "tmux" in capsys.readouterr().err


def test_open_commands_are_exactly_these():
    """Only these run outside a lead (Wai's shell, Qwen's OpenCode): adding one is a deliberate
    change (tests review 2026-11-17: `merge` added to OPEN_COMMANDS went unnoticed)."""
    assert {"launch", "list", "log", "retro", "followers",
                                 "chats", "open", "watch", "priority",
                                 "wake", "wall-say", "cloud",
                                     "autoclose", "stay", "resumed"} == cli.OPEN_COMMANDS


@pytest.mark.parametrize("cmd", sorted(set(cli.COMMANDS) - cli.OPEN_COMMANDS))
def test_every_lead_command_refuses_outside_a_lead(cmd, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main([cmd])
    assert e.value.code == 2 and "runs only from" in capsys.readouterr().err


def test_unknown_command_refused(capsys, monkeypatch):
    monkeypatch.setenv("MATES_LEAD", "1")
    with pytest.raises(SystemExit) as e:
        cli.main(["frobnicate"])
    assert e.value.code == 2 and "unknown command" in capsys.readouterr().err


def test_subcommand_refused_without_lead_env(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "LOG", tmp_path / "no-log.jsonl")
    with pytest.raises(SystemExit) as e:
        cli.main(["send", "1", "--reason", "r", "do it"])
    assert e.value.code != 0
    assert "MATES_LEAD" in capsys.readouterr().err
    root = tmp_path / "r"
    root.mkdir()
    monkeypatch.setenv("MATES_ROOT", str(root))
    session.save(str(root.resolve()), session.new_state(str(root.resolve())))
    for open_cmd in ("list", "log", "retro"):
        try:
            code = cli.main([open_cmd])
        except SystemExit as e:
            code = e.code
        err = capsys.readouterr().err
        assert "MATES_LEAD" not in err
        if open_cmd != "retro":  # retro comes with Task 8
            assert code == 0, err


def test_fresh_keeps_worktrees(tmp_path, monkeypatch, capsysbinary):
    root = _repo(tmp_path / "repo")
    log = _stub_tmux(tmp_path, monkeypatch)
    for n in (1, 2):
        session.ensure_worktree(root, n)
    wt1, wt2 = root / ".claude/worktrees/mates-qwen-1", root / ".claude/worktrees/mates-qwen-2"
    (wt2 / "a.txt").write_text("qwen's work\n")
    (wt2 / "new.py").write_text("x = 1\n")
    (wt1 / ".mates").mkdir()
    (wt1 / ".mates" / "done.md").write_text("done\n")  # protocol files are not work
    old = session.new_state(str(root))
    old["qwens"] = [_q(str(root), 1), _q(str(root), 2)]
    session.save(str(root), old)
    monkeypatch.chdir(root)
    monkeypatch.setenv("TMUX_PANE", "%0")

    assert cli.worktree_dirty(str(root), 1) == []
    assert sorted(cli.worktree_dirty(str(root), 2)) == ["a.txt", "new.py"]

    assert cli.main(["launch", "--fresh"]) == 0
    out = capsysbinary.readouterr()
    err = out.err.decode()
    assert "mates-qwen-2" in err and "a.txt" in err and "new.py" in err
    assert "mates-qwen-1" not in err
    assert (wt2 / "a.txt").read_text() == "qwen's work\n" and (wt2 / "new.py").exists()
    argv = out.out.split(b"\0")
    assert argv[-1] == b"" and argv[0] == b"env" and b"--session-id" in argv
    st = session.load(str(root))
    assert {q["n"]: q["closed"] for q in st["qwens"]} == {1: True, 2: True}  # kept for mates add
    calls = log.read_text()
    assert "split-window" not in calls and "QWEN_ROOT=" not in calls  # no Qwen pane opens
    assert f"set-option -p -t %0 @mates {session.repo_key(str(root))}:lead" in calls
    assert f"set-option -w -t %0 @mates-window {session.repo_key(str(root))}" in calls


def test_restore_reapplies_the_lead_width_and_stacks(tmp_path, monkeypatch, capsysbinary):
    root = _repo(tmp_path / "repo")
    log = _stub_tmux(tmp_path, monkeypatch)
    old = session.new_state(str(root))
    old["widths"] = [{"pane": "lead", "pct": 40}, {"pane": 2, "pct": 30}, {"pane": 1, "pct": 30}]
    # the old side-by-side shape (must not crash); open tasks bring both panes back
    old["qwens"] = [_q(str(root), 1, task={"id": "t1"}), _q(str(root), 2, task={"id": "t2"})]
    session.save(str(root), old)
    monkeypatch.chdir(root)
    monkeypatch.setenv("TMUX_PANE", "%0")
    assert cli.main(["launch"]) == 0
    calls = log.read_text().splitlines()
    splits = [c for c in calls if c.startswith("split-window")]
    assert "mates-qwen-2" in splits[0] and "-h" in splits[0] and "-t %0 -l 50%" in splits[0]  # saved order: 2 then 1
    assert "mates-qwen-1" in splits[1] and splits[1].startswith("split-window -d -v ") and "-t %1 " in splits[1]
    # only the lead's width is put back; the Qwen panes' heights are evened, not restored
    assert [c for c in calls if c.startswith("resize-pane")] == ["resize-pane -t %0 -x 40%"]


def test_qwen_cmd_marks_live_while_qwen_runs():
    script = cli.qwen_cmd("/r/.claude/worktrees/mates-qwen-1", root="/r")
    on, off = f"{cli.QWEN_LIVE} 1", f"-u -t \"$TMUX_PANE\" {cli.QWEN_LIVE}"
    assert script.index(on) < script.index("QWEN_ROOT=") < script.index("rc=$?") < script.index(off) \
        < script.index("@mates-failed 1")


def _run_wrapper(tmp_path, monkeypatch, go_rc, tag):
    """Run the qwen_cmd wrapper under bash with a stub tmux (wait-for exits `go_rc`,
    display prints `tag`) and a stub qwen that leaves a file. Returns (tmux calls, ran, stderr)."""
    root = _root(tmp_path)
    wt = Path(_wt(root, 1))
    wt.mkdir(parents=True, exist_ok=True)
    bindir = tmp_path / "wbin"
    bindir.mkdir()
    log = tmp_path / "wrapper-tmux.log"
    (bindir / "tmux").write_text('#!/bin/sh\necho "$*" >> "$WLOG"\n'
                                 '[ "$1" = wait-for ] && exit "$GO_RC"\n'
                                 '[ "$1" = display ] && printf %s "$TAG"\nexit 0\n')
    (bindir / "tmux").chmod(0o755)
    (bindir / "qwen").write_text('#!/bin/sh\ntouch "$WRAN"\n')
    (bindir / "qwen").chmod(0o755)
    ran = tmp_path / "qwen-ran"
    monkeypatch.setenv("MATES_QWEN", str(bindir / "qwen"))
    cmd = cli.qwen_cmd(str(wt), None, None, root)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "WLOG": str(log), "WRAN": str(ran),
           "GO_RC": str(go_rc), "TAG": tag, "TMUX_PANE": "%9", "SHELL": "/bin/true"}
    p = subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True, timeout=60)
    return log.read_text().splitlines(), ran.exists(), p.stderr


def test_wrapper_starts_qwen_only_after_go_and_a_tag(tmp_path, monkeypatch):
    calls, ran, err = _run_wrapper(tmp_path, monkeypatch, 0, "r:1")
    assert ran and not any("@mates-failed" in c for c in calls) and "set-option -p -t %9 allow-passthrough off" in calls


def test_wrapper_does_not_start_qwen_without_the_go_signal(tmp_path, monkeypatch):
    calls, ran, err = _run_wrapper(tmp_path, monkeypatch, 124, "r:1")
    assert not ran and "go signal" in err
    assert any("set-option -p -t %9 @mates-failed 1" in c for c in calls)


def test_wrapper_does_not_start_qwen_in_an_untagged_pane(tmp_path, monkeypatch):
    calls, ran, err = _run_wrapper(tmp_path, monkeypatch, 0, "")
    assert not ran and "not tagged" in err
    assert any("set-option -p -t %9 @mates-failed 1" in c for c in calls)


# --- a launch starts a repo's Qwen panes a few seconds apart (docs/bugs.md: two Qwen panes
# in one repo race for OpenCode's database at restart). PANE_STAGGER_S (default 5) is the gap
# between one pane's go signal and the next; the first pane is not delayed.

def test_launch_starts_panes_a_few_seconds_apart(m, monkeypatch):
    monkeypatch.setattr(cli, "PANE_STAGGER_S", 0.4, raising=False)
    m.no_panes()
    ids = iter(["%2", "%3"])
    monkeypatch.setattr(layout, "split", lambda argv: next(ids))
    hook = m.t / "on-any"  # the fake tmux runs it after logging each call
    hook.write_text(f"#!/bin/sh\nprintf '%s %s\\n' \"$(date +%s.%N)\" \"$(tail -1 '{m.t}/tmux.log')\""
                    f" >> '{m.t}/stamped.log'\n")
    hook.chmod(0o755)
    plan = {"qwens": [{"n": 1, "worktree": str(m.wt), "cmd": "true"},
                      {"n": 2, "worktree": _wt(str(m.root), 2), "cmd": "true"}]}
    t0 = time.time()
    got = cli._split_qwens(str(m.root), "%0", plan, [])
    assert [n for n, _ in got] == [1, 2]
    stamps = [float(line.split()[0]) for line in (m.t / "stamped.log").read_text().splitlines()
              if "wait-for -S mates-go-" in line]
    assert len(stamps) == 2
    assert stamps[0] - t0 < 0.4 and stamps[1] - stamps[0] >= 0.4
