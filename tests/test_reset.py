"""Discard, sync and merge reset the worktree: a running Qwen is stopped first, and a command that works for minutes writes only what it owns."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import subprocess
import time

import pytest

import cli
import guard
import runtime
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, SPIN_AGAIN, SPIN_FOOTER, _capture, _checked_and_diffed, _escape_presses, _escapes, _idle_since, _q, _reap, _rt_commit, _stopped, _used_screen
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


# --- discard stops a busy Qwen first (docs/bugs.md, 2026-11-12: a Qwen still in its turn went on
# editing the reset worktree for three hours). OpenCode needs two Escapes (the first only arms
# the interrupt); discard presses them and waits for the reply to stop, or refuses.

def _busy_pane(m):
    m.send()
    (m.t / "capture").write_text(_used_screen(EMPTY_BOX, SPIN_FOOTER))
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = time.time() - 600
    session.save(str(m.root), st)


def test_discard_stops_a_busy_pane_first(m):
    _busy_pane(m)
    _escapes(m)
    (m.wt / "a.txt").write_text("half done\n")
    code, out, err = m.run("discard", 1, "--share", "0")
    assert code == 0, err
    assert _escape_presses(m) == 2 and _stopped(m)
    assert (m.wt / "a.txt").read_text() == "a\n" and m.task() is None


def test_stop_presses_again_only_once_the_interrupt_is_armed(m):
    """The fixed 0.3 s gap lost the second press on a real pane; the stop waits for "esc again
    to interrupt" before pressing again."""
    _busy_pane(m)
    _escapes(m, arm_after=0.6)
    code, _, err = m.run("discard", 1, "--share", "0")
    assert code == 0, err
    assert _escape_presses(m) == 2 and _stopped(m)


def test_stop_needs_one_press_when_the_interrupt_is_armed_already(m):
    _busy_pane(m)
    _escapes(m, armed=True)  # someone pressed Escape once already
    code, _, err = m.run("discard", 1, "--share", "0")
    assert code == 0, err
    assert _escape_presses(m) == 1 and _stopped(m)


def test_busy_reads_the_armed_footer_as_busy(m):
    """After the first Escape OpenCode's footer says "esc again to interrupt" while the reply
    goes on; the spinner rule matched only "esc interrupt", so the pane read idle."""
    m.ses("ses_1", updated_s=time.time() - 50)
    m.msg("ses_1", "assistant", time.time() - 60, completed_s=time.time() - 50, finish="stop")
    for footer in (SPIN_AGAIN, SPIN_AGAIN_WRAPPED):
        _capture(m, _used_screen(EMPTY_BOX, footer))
        assert cli.screen_busy("%1") is True
        code, _, err = m.run("send", 1, "--reason", "r", "--continue", "task")
        assert code != 0 and "busy" in err and m.buffers() == []


def test_discard_refuses_a_pane_that_keeps_replying(m, monkeypatch):
    monkeypatch.setattr(cli, "STOP_S", 0.5)
    monkeypatch.setattr(cli, "STOP_ARM_S", 0.3)
    _busy_pane(m)
    (m.wt / "a.txt").write_text("half done\n")
    code, _, err = m.run("discard", 1, "--share", "0")
    assert code != 0 and "still replying" in err and "mates remove 1" in err
    assert (m.wt / "a.txt").read_text() == "half done\n" and m.task() is not None


def test_discard_failed_logs_failed(m):
    m.send()
    assert m.run("discard", 1, "--failed")[0] == 0
    assert [r["outcome"] for r in m.log()] == ["failed"]
    assert m.git("for-each-ref", "refs/mates/discarded/") == ""  # nothing to keep


def test_discard_of_a_task_never_sent_logs_unsent_not_failed(m):
    m.send()
    st = m.state()
    st["qwens"][0]["task"]["attempts"] = 0  # opened, never sent to Qwen (a probe)
    session.save(str(m.root), st)
    assert m.run("discard", 1)[0] == 0   # no --share asked: Qwen did nothing
    assert [r["outcome"] for r in m.log()] == ["unsent"]


def test_diff_ignores_qwen_attributes(m):
    """A Qwen `.gitattributes` cannot hide a change from the lead or from the guard flags."""
    m.send()
    (m.wt / ".gitattributes").write_text("*.txt -diff\n")
    (m.wt / "tests").mkdir()
    (m.wt / "tests" / ".gitattributes").write_text("*.py binary\n")
    (m.wt / "tests" / "test_a.py").write_text("import pytest\n@pytest.mark.skip\ndef test_x(): pass\n")
    (m.wt / "a.txt").write_text("PAYLOAD\n")
    (m.wt / "café.bin").write_bytes(b"\x00\x01binary")  # a name git quotes, binary content
    assert m.run("check", 1, "--", "true")[0] == 0
    code, out, _ = m.run("diff", 1)
    assert code == 0
    assert "+PAYLOAD" in out and "+@pytest.mark.skip" in out
    assert "Binary files" not in out  # --text: even the binary file shows its bytes
    flags = m.task()["flags"]
    assert "test-skipped:tests/test_a.py" in flags and "hook-path:.gitattributes" in flags
    assert "unnamed-file:café.bin" in flags


def test_no_filter_runs_from_qwen_attributes(m):
    """A lead-config filter, assigned by a Qwen `.gitattributes`, never runs as Wai:
    not in snapshot, check, diff, sync, merge or discard."""
    canary = m.t / "filter-canary"
    for var in ("clean", "smudge"):
        m.git("config", f"filter.evil.{var}", f"echo {var} >> {canary}; cat")
    m.git("config", "filter.evil.process", f"sh -c 'echo process >> {canary}'")
    m.git("config", "filter.lfs.clean", f"echo lfs >> {canary}; cat")
    m.send()
    (m.wt / ".gitattributes").write_text("* filter=evil\n*.bin filter=lfs\n")
    (m.wt / "a.txt").write_text("b\n")
    (m.wt / "x.bin").write_text("pointer?\n")
    # the attack is real: plain git in the worktree runs the filter
    probe = m.t / "probe-index"
    subprocess.run(["git", "add", "-A"], cwd=m.wt, capture_output=True,
                   env={"PATH": "/usr/bin:/bin", "HOME": str(m.t), "GIT_INDEX_FILE": str(probe)})
    assert canary.exists()
    canary.unlink()
    assert cli.worktree_dirty(str(m.root), 1)
    assert m.run("check", 1, "--", "true")[0] == 0
    assert m.run("diff", 1)[0] == 0
    m.lead_commit("b.txt", "lead\n")
    assert m.run("sync", 1)[0] == 0
    _checked_and_diffed(m)
    assert m.run("merge", 1, "--ack", ",".join(guard.needs_ack(m.task()["flags"])))[0] == 0, "merge"  # .gitattributes: a hook-path flag
    assert not canary.exists()
    m.send("next")
    (m.wt / "a.txt").write_text("again\n")
    assert m.run("check", 1, "--", "true")[0] == 0
    assert m.run("discard", 1, "--share", "0")[0] == 0
    assert not canary.exists()


SPIN_AGAIN_WRAPPED = ["   ⬝⬝⬝⬝■■■■  esc again", "   to interrupt    35.3K (54%)", "   ctrl+p commands"]


# --- 2026-11-17 reviews: a command that works for minutes writes only what it owns. A whole-state
# save from the copy loaded at the start undid what other commands did meanwhile (a `send 2`
# during a long `check 1` lost pane 2's task; `parallel on` reverted). Each command now changes
# its own entry, and only its own fields, through session.update under the lock.

def _two_panes(m):
    st = m.state()
    st["qwens"].append(_q(str(m.root), 2))
    session.save(str(m.root), st)


def _elsewhere(m, parallel=True):
    """What other commands do meanwhile: pane 2 gets a task, parallel turns on."""
    def apply(st):
        st["parallel"] = parallel
        next(q for q in st["qwens"] if q["n"] == 2)["task"] = {"id": "sent-meanwhile", "direct": False, "attempts": 1}
    session.update(str(m.root), apply)


def _kept_elsewhere(m):
    st = m.state()
    pane2 = next(q for q in st["qwens"] if q["n"] == 2)
    assert st["parallel"] is True, "parallel on was reverted"
    assert (pane2["task"] or {}).get("id") == "sent-meanwhile", "pane 2's task was lost"


def test_check_keeps_what_other_commands_wrote_meanwhile(m, monkeypatch):
    _two_panes(m)
    m.send()
    monkeypatch.setattr(cli, "run_check", lambda *a, **k: (_elsewhere(m), (0, "ok"))[1])
    assert m.run("check", 1, "--", "true")[0] == 0
    _kept_elsewhere(m)
    assert m.task()["checked_tree"] and m.task()["check_cmd"] == "true"


def test_check_of_direct_work_keeps_what_others_wrote(m, monkeypatch):
    _two_panes(m)
    monkeypatch.setattr(cli, "run_check", lambda *a, **k: (_elsewhere(m), (0, "ok"))[1])
    assert m.run("check", 1, "--", "true")[0] == 0
    _kept_elsewhere(m)
    assert m.task()["direct"] and m.task()["checked_tree"]


def test_runtime_keeps_what_other_commands_wrote_meanwhile(m, monkeypatch):
    _rt_commit(m)
    _two_panes(m)
    build = runtime.ensure_runtime

    def slow(*a, **k):
        d = build(*a, **k)
        _elsewhere(m)
        return d
    monkeypatch.setattr(runtime, "ensure_runtime", slow)
    assert m.run("runtime", "--reason", "r")[0] == 0
    _kept_elsewhere(m)
    assert m.state()["runtime"] and m.state()["qwens"][0]["runtime"] == m.state()["runtime"]


def test_send_check_keeps_what_other_commands_wrote_meanwhile(m, monkeypatch):
    _two_panes(m)
    monkeypatch.setattr(cli, "run_check", lambda *a, **k: (_elsewhere(m), (1, "red"))[1])
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "false", "task")
    assert code == 0, err
    _kept_elsewhere(m)
    assert m.task()["send_check"] == "false"


def test_discard_keeps_what_other_commands_wrote_meanwhile(m, monkeypatch):
    _two_panes(m)
    m.send()
    reset = cli._reset_worktree
    monkeypatch.setattr(cli, "_reset_worktree", lambda *a, **k: (_elsewhere(m), reset(*a, **k))[1])
    assert m.run("discard", 1, "--share", "0")[0] == 0
    _kept_elsewhere(m)
    assert m.task() is None


def test_sync_and_diff_keep_what_others_wrote(m):
    _two_panes(m)
    m.send()
    (m.wt / "a.txt").write_text("b\n")
    _checked_and_diffed(m)
    _elsewhere(m)
    m.lead_commit("b.txt", "lead\n")
    assert m.run("sync", 1)[0] == 0
    _kept_elsewhere(m)
    assert m.run("diff", 1)[0] == 0
    _kept_elsewhere(m)


def test_parallel_changes_only_its_own_field(m):
    _two_panes(m)
    m.send()
    st = m.state()
    st["parallel"] = False
    session.save(str(m.root), st)
    assert m.run("parallel", "on", "--reason", "r")[0] == 0
    assert m.state()["parallel"] is True and m.task() is not None


def test_answer_writes_only_its_task(m, monkeypatch):
    _two_panes(m)
    m.send()
    real = cli.busy

    def busy_then_elsewhere(*a, **k):
        _elsewhere(m)
        return real(*a, **k)
    monkeypatch.setattr(cli, "busy", busy_then_elsewhere)
    assert m.run("answer", 1, "go on")[0] == 0
    _kept_elsewhere(m)
    assert m.task()["questions"][0]["a"] == "go on"


def test_reaper_marking_a_gone_pane_closed_keeps_other_entries(m, monkeypatch):
    """The reaper's _find saved its stale copy when another pane was gone."""
    _two_panes(m)
    m.lead_pane()  # pane 2 has no tmux pane: it is gone while the lead is there
    _idle_since(m, 1900, n=2)
    real = session.find_pane

    def gone_then_elsewhere(root, n):
        if n == 2:
            _elsewhere(m)  # a send reaches pane 2 while the reaper is looking
        return real(root, n)
    monkeypatch.setattr(session, "find_pane", gone_then_elsewhere)
    _reap(m)
    st = m.state()
    pane2 = next(q for q in st["qwens"] if q["n"] == 2)
    assert (pane2["task"] or {}).get("id") == "sent-meanwhile" and not pane2.get("closed")
    assert st["parallel"] is True


# --- sync and merge reset the worktree: a running Qwen is stopped first, and the work is on a
# ref before anything is overwritten.

def _refs(m):
    return m.git("for-each-ref", "refs/mates/discarded/").splitlines()


def _go_busy(m):
    """The open task's pane is replying (the spinner shows)."""
    (m.t / "capture").write_text(_used_screen(EMPTY_BOX, SPIN_FOOTER))
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = time.time() - 600
    session.save(str(m.root), st)


def test_sync_stops_a_busy_pane_first_and_refuses_when_it_cannot(m, monkeypatch):
    m.send()
    (m.wt / "a.txt").write_text("qwen's line\n")
    m.lead_commit("b.txt", "lead\n")
    monkeypatch.setattr(cli, "STOP_S", 0.5)
    monkeypatch.setattr(cli, "STOP_ARM_S", 0.3)
    _go_busy(m)
    code, _, err = m.run("sync", 1)
    assert code != 0 and "still replying" in err
    assert (m.wt / "a.txt").read_text() == "qwen's line\n" and not (m.wt / "b.txt").exists()


def test_sync_stops_a_busy_pane_that_will_stop(m):
    m.send()
    (m.wt / "a.txt").write_text("qwen's line\n")
    m.lead_commit("b.txt", "lead\n")
    _go_busy(m)
    _escapes(m)
    code, _, err = m.run("sync", 1)
    assert code == 0, err
    assert _escape_presses(m) == 2 and (m.wt / "b.txt").exists()


def test_merge_stops_a_busy_pane_first_and_refuses_when_it_cannot(m, monkeypatch):
    m.send()
    _checked_and_diffed(m)
    monkeypatch.setattr(cli, "STOP_S", 0.5)
    monkeypatch.setattr(cli, "STOP_ARM_S", 0.3)
    _go_busy(m)
    before = m.git("rev-parse", "HEAD")
    code, _, err = m.run("merge", 1)
    assert code != 0 and "still replying" in err
    assert m.git("rev-parse", "HEAD") == before and m.task() is not None


def test_sync_keeps_the_work_on_a_ref_before_it_resets(m, monkeypatch):
    m.send()
    (m.wt / "a.txt").write_text("qwen's line\n")
    m.lead_commit("b.txt", "lead\n")
    seen = []

    def spy(*a, **k):
        seen.append(_refs(m))
        raise RuntimeError("killed between the reset and the read-tree")
    monkeypatch.setattr(cli, "_reset_worktree", spy)
    assert m.run("sync", 1)[0] == 3  # the RuntimeError ends the command; nothing else ran
    assert len(seen[0]) == 1
    assert m.git("show", seen[0][0].split()[-1] + ":a.txt") == "qwen's line"


def test_sync_read_tree_failure_keeps_the_work_on_the_ref(m, monkeypatch):
    m.send()
    (m.wt / "a.txt").write_text("qwen's line\n")
    (m.wt / "new.py").write_text("n = 1\n")
    m.lead_commit("b.txt", "lead\n")
    real = cli.git_safe

    def failing(root, n, *args, **k):
        if args[:2] == ("read-tree", "-m"):
            raise cli.GitError("read-tree broke")
        return real(root, n, *args, **k)
    monkeypatch.setattr(cli, "git_safe", failing)
    code, _, err = m.run("sync", 1)
    assert code == 1 and "refs/mates/discarded/" in err
    (ref,) = _refs(m)
    ref = ref.split()[-1]
    assert m.git("show", f"{ref}:a.txt") == "qwen's line" and m.git("show", f"{ref}:new.py") == "n = 1"


def test_sync_with_the_lead_at_the_base_does_nothing(m):
    m.send()
    (m.wt / "a.txt").write_text("qwen's line\n")
    before = m.task()
    code, out, err = m.run("sync", 1)
    assert code == 0 and "nothing to sync" in out
    assert m.task() == before and _refs(m) == [] and (m.wt / "a.txt").read_text() == "qwen's line\n"


def test_merge_closes_the_task_before_it_logs(m, monkeypatch):
    """A kill between the two used to leave the task open on merged code: a re-merge made an
    empty duplicate commit and a second accepted line."""
    m.send()
    _checked_and_diffed(m)

    def killed(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli, "log_attempt", killed)
    with pytest.raises(KeyboardInterrupt):
        cli.main(["merge", "1"])
    assert m.task() is None and m.git("log", "-1", "--format=%s").startswith("mates qwen-1")
