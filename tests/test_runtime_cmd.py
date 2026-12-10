"""`mates runtime` and `mates restart N`: a runtime set by hand survives a restart."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import time
from pathlib import Path

import cli
import runtime
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import _idle_since, _old_chat, _q, _reap, _root, _rt_commit, _wt
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


def test_runtime_needs_a_committed_script(m):
    code, _, err = m.run("runtime", "--reason", "pytest for the checks")
    assert code == 2 and ".mates/runtime.sh" in err and "commit" in err


def test_runtime_needs_a_reason(m):
    _rt_commit(m)
    code, _, _ = m.run("runtime")
    assert code == 2 and m.state().get("runtime") is None


def test_runtime_builds_and_restarts_idle_panes(m):
    _rt_commit(m)
    m.ses("ses_1")
    code, out, err = m.run("runtime", "--reason", "pytest for the checks")
    assert code == 0, err
    rt = m.state()["runtime"]
    assert Path(rt).parent.parent == m.private / "mates" / "runtimes" and (Path(rt) / "env").is_file()
    calls = m.tmux_calls()
    respawn = next(c for c in calls if c.startswith("respawn-pane"))
    assert respawn.startswith(f"respawn-pane -k -t %1 -c {m.root} ")
    assert f"QWEN_RUNTIME={rt}" in respawn and "-s ses_1" in respawn  # the chat is kept
    unlive = f"set-option -p -u -t %1 {cli.QWEN_LIVE}"
    assert calls.index(unlive) < calls.index(respawn) < calls.index("wait-for -S mates-go-%1")
    assert "restarted Qwen pane 1" in out


def test_runtime_refuses_busy_pane(m):
    _rt_commit(m)
    m.ses("ses_1")
    m.msg("ses_1", "user", time.time())  # a message with no reply yet
    code, _, err = m.run("runtime", "--reason", "r")
    assert code != 0 and "busy" in err
    assert m.state().get("runtime") is None and not any(c.startswith("respawn-pane") for c in m.tmux_calls())


def test_runtime_refuses_typed_input(m):
    _rt_commit(m)
    m.input("┃  half a sentence Wai is typ\n")
    code, _, err = m.run("runtime", "--reason", "r")
    assert code != 0 and "input box" in err and m.state().get("runtime") is None


def test_runtime_unchanged_restarts_nothing(m):
    _rt_commit(m)
    assert m.run("runtime", "--reason", "r")[0] == 0
    before = len([c for c in m.tmux_calls() if c.startswith("respawn-pane")])
    code, out, _ = m.run("runtime", "--reason", "r")
    assert code == 0 and "unchanged" in out
    assert len([c for c in m.tmux_calls() if c.startswith("respawn-pane")]) == before


def test_runtime_failure_keeps_the_old_runtime(m):
    _rt_commit(m, "# lockfiles: a.txt\necho no-such-package >&2; exit 3\n")
    code, _, err = m.run("runtime", "--reason", "r")
    assert code == 1 and "no-such-package" in err
    assert m.state().get("runtime") is None and not any(c.startswith("respawn-pane") for c in m.tmux_calls())
    assert m.log()[-1]["route"] == "runtime" and m.log()[-1]["outcome"] == "failed"


def test_runtime_is_logged(m):
    _rt_commit(m)
    assert m.run("runtime", "--reason", "pytest for the checks")[0] == 0
    rec = m.log()[-1]
    assert (rec["route"], rec["outcome"], rec["reason"]) == ("runtime", "accepted", "pytest for the checks")
    assert rec["runtime"] == Path(m.state()["runtime"]).name and rec["restarted"] == [1]


def test_runtime_restarts_a_pane_left_on_an_old_runtime(m):
    _rt_commit(m)
    assert m.run("runtime", "--reason", "r")[0] == 0
    st = m.state()
    st["qwens"][0]["runtime"] = "/old/runtime"  # it was busy when the runtime last changed
    session.save(str(m.root), st)
    code, out, _ = m.run("runtime", "--reason", "r")
    assert code == 0 and "restarted Qwen pane 1" in out
    assert m.state()["qwens"][0]["runtime"] == m.state()["runtime"]


def test_runtime_skips_a_pane_that_got_busy_during_the_build(m, monkeypatch):
    _rt_commit(m)
    m.ses("ses_1")
    build = runtime.ensure_runtime

    def slow_build(*a, **k):  # Qwen starts a turn while the build runs
        d = build(*a, **k)
        m.msg("ses_1", "user", time.time())
        return d
    monkeypatch.setattr(runtime, "ensure_runtime", slow_build)
    code, out, _ = m.run("runtime", "--reason", "r")
    assert code == 0 and "pane 1" in out and "busy" in out
    assert not any(c.startswith("respawn-pane") for c in m.tmux_calls())
    st = m.state()
    assert st["runtime"] and st["qwens"][0]["runtime"] != st["runtime"]  # a rerun restarts it


def test_runtime_skips_a_pane_wai_typed_in_during_the_build(m, monkeypatch):
    _rt_commit(m)
    build = runtime.ensure_runtime

    def slow_build(*a, **k):
        d = build(*a, **k)
        m.input("┃  half a sentence Wai is typ\n")
        return d
    monkeypatch.setattr(runtime, "ensure_runtime", slow_build)
    code, out, _ = m.run("runtime", "--reason", "r")
    assert code == 0 and "input box" in out
    assert not any(c.startswith("respawn-pane") for c in m.tmux_calls())


def test_launch_never_builds_a_runtime(m):
    _rt_commit(m)
    warnings = []
    assert cli._runtime(str(m.root), warnings) is None
    assert any("mates runtime" in w for w in warnings)
    assert not (m.private / "mates" / "runtimes").exists() or not any((m.private / "mates" / "runtimes").rglob("*.ok"))


def test_launch_uses_a_built_runtime(m):
    _rt_commit(m)
    assert m.run("runtime", "--reason", "r")[0] == 0
    warnings = []
    assert cli._runtime(str(m.root), warnings) == m.state()["runtime"] and warnings == []


def test_runtime_shows_what_it_builds(m):
    _rt_commit(m)
    code, out, _ = m.run("runtime", "--reason", "r")
    assert code == 0 and ".mates/runtime.sh" in out and "a.txt" in out


# --- a restart keeps a runtime set by hand (docs/bugs.md: a restart drops a runtime set by
# hand), `mates parallel on|off` replaces editing the saved state by hand, and the lead's proof
# files reach panes and checks read-only (bin/qwen QWEN_PROOFS, bound at /opt/proofs as
# $MATES_PROOFS; a repo's proofs live in <repo root>/.mates/proofs/).

def test_launch_plan_keeps_a_hand_set_runtime(tmp_path):
    root = _root(tmp_path)
    hand = tmp_path / "hand-rt"
    hand.mkdir()
    old = session.new_state(root)
    old["runtime"] = str(hand)
    old["qwens"] = [_q(root, 1, task={"id": "t"})]  # an open task: a restore reopens its pane
    plan = cli.launch_plan(old, root, False, [], runtime_dir=None)
    assert plan["state"]["runtime"] == str(hand)
    assert f"QWEN_RUNTIME={hand}" in plan["qwens"][0]["cmd"]
    assert any(str(hand) in w and ".mates/runtime.sh" in w for w in plan["warnings"])


def test_launch_plan_built_runtime_wins_over_a_hand_set_one(tmp_path):
    root = _root(tmp_path)
    hand = tmp_path / "hand-rt"
    hand.mkdir()
    old = session.new_state(root)
    old["runtime"] = str(hand)
    old["qwens"] = [_q(root, 1, task={"id": "t"})]  # an open task: a restore reopens its pane
    plan = cli.launch_plan(old, root, False, [], runtime_dir="/srv/rt/built")
    assert plan["state"]["runtime"] == "/srv/rt/built"
    assert "QWEN_RUNTIME=/srv/rt/built" in plan["qwens"][0]["cmd"]


def test_launch_plan_drops_a_hand_set_runtime_that_is_gone(tmp_path):
    root = _root(tmp_path)
    old = session.new_state(root)
    old["runtime"] = str(tmp_path / "deleted-rt")
    old["qwens"] = [_q(root, 1, task={"id": "t"})]  # an open task: a restore reopens its pane
    plan = cli.launch_plan(old, root, False, [], runtime_dir=None)
    assert plan["state"]["runtime"] is None and "QWEN_RUNTIME=" not in plan["qwens"][0]["cmd"]
    assert any("deleted-rt" in w for w in plan["warnings"])


def test_parallel_on_off(m):
    code, out, err = m.run("parallel", "on", "--reason", "two independent plan tasks")
    assert code == 0, err
    assert m.state()["parallel"] is True and "parallel on" in out
    rec = m.log()[-1]
    assert (rec["route"], rec["summary"], rec["reason"]) == ("parallel", "parallel on", "two independent plan tasks")
    code, out, err = m.run("parallel", "off", "--reason", "one task left")
    assert code == 0, err
    assert m.state()["parallel"] is False and m.log()[-1]["summary"] == "parallel off"


def test_parallel_needs_on_or_off_and_a_reason(m):
    assert m.run("parallel", "maybe", "--reason", "r")[0] != 0
    assert m.run("parallel", "on")[0] != 0
    assert m.state().get("parallel") in (None, False)


def test_qwen_cmd_passes_the_proofs_folder(tmp_path):
    root = _root(tmp_path)
    assert "QWEN_PROOFS=" not in cli.qwen_cmd(_wt(root, 1), None, None, root)
    proofs = Path(root) / ".mates" / "proofs"
    proofs.mkdir(parents=True)
    assert f"QWEN_PROOFS={proofs}" in cli.qwen_cmd(_wt(root, 1), None, None, root)


def test_stray_sandbox_variables_never_reach_the_pane_or_the_check(tmp_path, monkeypatch, m):
    monkeypatch.setenv("QWEN_PROOFS", "/stray/proofs")
    monkeypatch.setenv("QWEN_RUNTIME", "/stray/runtime")
    root = _root(tmp_path)
    cmd = cli.qwen_cmd(_wt(root, 1), None, None, root)
    assert "env -u QWEN_RUNTIME -u QWEN_PROOFS -u QWEN_CHECK_DIR -u QWEN_ROOT -u QWEN_GIT_RO " in cmd
    assert "/stray" not in cmd
    assert cli.sandbox_env(root, None) == {}
    m.send()
    code, out, _ = m.run("check", 1, "--", 'echo "p=${QWEN_PROOFS:-none} r=${QWEN_RUNTIME:-none}"')
    assert code == 0 and "p=none" in out and "/stray" not in out


def test_check_passes_the_proofs_folder(m):
    m.send()
    code, out, _ = m.run("check", 1, "--", 'echo "proofs=${QWEN_PROOFS:-none}"')
    assert code == 0 and "proofs=none" in out
    proofs = m.root / ".mates" / "proofs"
    proofs.mkdir(parents=True)
    code, out, _ = m.run("check", 1, "--", 'echo "proofs=${QWEN_PROOFS:-none}"')
    assert code == 0 and f"proofs={proofs}" in out


def test_lead_prompt_says_where_proofs_go():
    text = (Path(cli.__file__).parent / "lead.md").read_text()
    assert ".mates/proofs" in text and "$MATES_PROOFS" in text


def test_reap_never_overwrites_a_task_sent_meanwhile(m, monkeypatch):
    """reap reads the state, then spends seconds on tmux and the database: a `send` that
    attaches a task in that time must keep it (a whole-state save from reap's stale copy
    used to write the entry back without its task). The audit found it, 2026-11-13."""
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    real = cli.input_empty

    def send_meanwhile(pane):  # another command attaches a task while reap is looking
        st = session.load(str(m.root))
        st["qwens"][0]["task"] = {"id": "sent-meanwhile", "direct": False, "attempts": 1}
        session.save(str(m.root), st)
        return real(pane)
    monkeypatch.setattr(cli, "input_empty", send_meanwhile)
    _reap(m)
    q = m.state()["qwens"][0]
    assert q["task"]["id"] == "sent-meanwhile" and not q.get("closed")
    assert not any(c.startswith("kill-pane") for c in m.tmux_calls())


# --- mates restart N: one idle pane onto the current code, its chat kept ---------------------

def test_restart_respawns_an_idle_pane_with_its_chat(m):
    m.ses("ses_1")
    code, out, err = m.run("restart", 1)
    assert code == 0, err
    respawn = next(c for c in m.tmux_calls() if c.startswith("respawn-pane"))
    assert respawn.startswith(f"respawn-pane -k -t %1 -c {m.root} ") and "-s ses_1" in respawn
    assert "restarted Qwen pane 1 (%1) with its chat" in out


def test_restart_refuses_a_busy_pane(m):
    m.ses("ses_1")
    m.msg("ses_1", "user", time.time())  # a message with no reply yet
    code, _, err = m.run("restart", 1)
    assert code == 3 and "busy" in err and not any(c.startswith("respawn-pane") for c in m.tmux_calls())


def test_restart_refuses_typed_input(m):
    m.input("┃  half a sentence Wai is typ\n")
    code, _, err = m.run("restart", 1)
    assert code == 3 and "input box" in err


def test_restart_needs_an_open_pane(m):
    code, _, err = m.run("restart", 2)
    assert code != 0 and "no open Qwen pane 2" in err


def test_the_lead_runs_without_mimallocs_hole_purge(m):
    """Bun 1.4.4 segfaulted in mimalloc's idle purge-holes step (Spire, 2026-11-18): the lead's
    claude runs with that step off."""
    argv = cli._claude_argv(m.root, [], [])
    assert "MIMALLOC_PURGE_HOLES=0" in argv[:argv.index(cli._claude())]


def test_a_sent_back_attempt_logs_its_guard_flags_without_a_diff(m):
    """The retro for 11-17: an attempt left scratch files at the repo root and logged flags: []
    because the lead sent it back before running mates diff."""
    m.send()
    (m.wt / "scratch.txt").write_text("notes\n")
    code, _, err = m.run("answer", 1, "--sendback", "the result must be b")
    assert code == 0, err
    (rec,) = m.log()
    assert rec["outcome"] == "sent-back" and "unnamed-file:scratch.txt" in rec["flags"]
