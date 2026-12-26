"""Open task numbers and caps, `launch --fresh`, and how much of a task Qwen did."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import json
import sqlite3
import time
import uuid
from pathlib import Path

import pytest

import cli
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, SPIN_FOOTER, _after, _asst, _capture, _checked_and_diffed, _during_base_check, _git, _lead_transcript, _q, _repo, _send_check, _stub_tmux, _usage, _used_screen
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


# --- at most QWEN_TASK_CAP (3) open Qwen tasks machine-wide (owner decision, 2026-11-13:
# with 5 panes on the one model slot each reply waited ~7.5 min). Open = a task sent by a lead
# (not Wai's direct work) on a pane that is not closed, in any repo's saved state. A send past
# the cap is refused and names the panes holding tasks as <repo folder>:<n>; re-sending a
# task that is already open does not count twice.

def _other_task(m, name, n=1, **task):
    root = str(m.t / name)
    st = session.new_state(root)
    st["qwens"] = [_q(root, n, task={"id": uuid.uuid4().hex[:12], "direct": False, **task})]
    session.save(root, st)


def test_send_refused_past_the_machine_wide_cap(m):
    for name in ("alpha", "beta", "gamma"):
        _other_task(m, name)
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "cap" in err and m.buffers() == []
    assert "alpha:1" in err and "beta:1" in err and "gamma:1" in err


def test_cap_ignores_direct_work_and_closed_panes(m):
    _other_task(m, "alpha")
    _other_task(m, "beta", direct=True)  # Wai's own work with Qwen
    root = str(m.t / "gamma")
    st = session.new_state(root)
    st["qwens"] = [_q(root, 1, closed=True, task={"id": "t", "direct": False})]
    session.save(root, st)
    m.send("task")
    assert m.buffers()


def test_cap_lets_an_open_task_be_resent(m):
    _other_task(m, "alpha")
    _other_task(m, "beta")
    m.send("first")  # this repo's task is the third
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = time.time() - 60
    session.save(str(m.root), st)
    m.send("again")  # attempt 2 of the same task: still three
    assert m.task()["attempts"] == 2


# --- per-task Qwen numbers across every session in the worktree (Wai, 2026-11-13: keep the
# 64K context and count compactions per task for a week). A pane restart gives the task a new
# OpenCode session, so tokens and compactions are summed over every top-level session whose
# directory is the worktree, for messages since the attempt began (the retro saw
# worker_tokens 0 on 8 rows that ran for hours).

def _usage_msg(m, sid, created, tokens=None, compaction=False):
    data = {"role": "assistant", "time": {"created": int(created * 1000), "completed": int((created + 1) * 1000)},
            "finish": "stop"}
    if tokens:
        data["tokens"] = {"input": tokens[0], "output": tokens[1], "reasoning": 0, "cache": {"read": 0, "write": 0}}
    if compaction:
        data.update(mode="compaction", agent="compaction", summary=True)
    con = sqlite3.connect(m.db)
    con.execute("INSERT INTO message VALUES (?, ?, ?, ?, ?)",
                (uuid.uuid4().hex, sid, int(created * 1000), int((created + 1) * 1000), json.dumps(data)))
    con.commit()
    con.close()


def test_log_counts_tokens_and_compactions_across_sessions(m):
    m.on_enter_creates_session("ses_1")
    m.send()
    t = time.time()
    _usage_msg(m, "ses_1", t + 1, tokens=(100, 10))
    _usage_msg(m, "ses_1", t + 2, compaction=True)
    _usage_msg(m, "ses_1", t + 2.5)  # OpenCode always carries on after a compaction
    m.ses("ses_2", updated_s=t + 3)  # the pane restarted: a new session in the same worktree
    _usage_msg(m, "ses_2", t + 4, compaction=True)
    _usage_msg(m, "ses_2", t + 5, tokens=(50, 5))
    m.ses("ses_x", updated_s=t + 3, directory=m.t / "elsewhere")
    _usage_msg(m, "ses_x", t + 4, tokens=(999, 999))  # another worktree: not counted
    _checked_and_diffed(m)
    assert m.run("merge", 1)[0] == 0
    rec = m.log()[-1]
    assert rec["worker_tokens"] == 165 and rec["compactions"] == 2


# --- the 3-task cap holds when two leads send at once.

def _other_repo_tasks(m, count):
    other = str(m.t / "elsewhere")
    st = {"root": other, "qwens": [_q(other, i, task={"id": f"t{i}", "direct": False}) for i in range(1, count + 1)]}
    session.STATE_DIR.mkdir(parents=True, exist_ok=True)
    (session.STATE_DIR / "elsewhere.json").write_text(json.dumps(st))


def test_cap_is_rechecked_right_before_the_task_is_written(m, monkeypatch):
    _during_base_check(m, monkeypatch, lambda: _other_repo_tasks(m, cli.QWEN_TASK_CAP))
    code, _, err = m.run("send", 1, "--reason", "r", "--check", "false", "task")
    assert code != 0 and "cap" in err and m.buffers() == [] and m.task() is None


def test_cap_count_and_reservation_run_under_a_machine_wide_lock(m, monkeypatch):
    import fcntl
    held = []
    real = cli._open_qwen_tasks

    def spy():
        cli.cap_lock_path().parent.mkdir(parents=True, exist_ok=True)
        with open(cli.cap_lock_path(), "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held.append(False)
            except BlockingIOError:
                held.append(True)
        return real()
    monkeypatch.setattr(cli, "_open_qwen_tasks", spy)
    m.send()
    assert held and held[-1] is True


# --- `mates launch --fresh` drops no open task silently.

def test_fresh_keeps_each_open_tasks_work_logs_it_escalated_and_clears_it(tmp_path, monkeypatch, capsysbinary):
    root = _repo(tmp_path / "repo")
    _stub_tmux(tmp_path, monkeypatch)
    for n in (1, 2):
        session.ensure_worktree(root, n)
    base = _git(root, "rev-parse", "HEAD")
    (root / ".claude/worktrees/mates-qwen-1/a.txt").write_text("work one\n")
    (root / ".claude/worktrees/mates-qwen-2/a.txt").write_text("work two\n")
    task = {"id": "t", "summary": "s", "reason": "r", "files": [], "base": base, "direct": False,
            "sent_ts": 1, "attempt_ts": 1, "paste_ts": 1, "attempts": 1, "opencode_session": None,
            "questions": [], "diffed_tree": None, "flags": [], "checked_tree": None, "check_cmd": None}
    old = session.new_state(str(root))
    old["qwens"] = [_q(str(root), 1, task=dict(task, id="t1")), _q(str(root), 2, closed=True, task=dict(task, id="t2"))]
    session.save(str(root), old)
    monkeypatch.chdir(root)
    monkeypatch.setenv("TMUX_PANE", "%0")
    assert cli.main(["launch", "--fresh"]) == 0
    capsysbinary.readouterr()
    st = session.load(str(root))
    assert [q["task"] for q in st["qwens"]] == [None, None]
    lines = [json.loads(x) for x in cli.LOG.read_text().splitlines()]
    assert sorted((r["task_id"], r["outcome"]) for r in lines) == [("t1", "escalated"), ("t2", "escalated")]
    refs = _git(root, "for-each-ref", "--format=%(refname)", "refs/mates/discarded/").splitlines()
    assert len(refs) == 2
    assert sorted(_git(root, "show", f"{r}:a.txt") for r in refs) == ["work one", "work two"]


def test_send_check_is_logged_even_when_review_clears_the_check(m):
    m.on_enter_creates_session("ses_1")
    assert _send_check(m, "test -f done.txt")[0] == 0
    assert m.run("discard", 1, "--share", "0")[0] == 0
    (rec,) = m.log()
    assert rec["send_check"] == "test -f done.txt" and rec["red_on_base"] is True


def test_lead_since_moves_at_send(m):
    m.on_enter_creates_session("ses_1")
    before = time.time()
    m.send()
    assert m.state()["qwens"][0]["lead_since"] >= before
    st = m.state()
    st["qwens"][0]["lead_since"] = before - 5000  # an old mark (the pane's previous log line)
    session.save(str(m.root), st)
    m.send("second try")  # the same task sent again
    assert m.state()["qwens"][0]["lead_since"] >= before


def test_log_route_counts_lead_tokens_since_the_last_log_line(m):
    import logrec
    now = time.time()
    logrec.append(cli.LOG, {"repo": str(m.root.resolve()), "task_id": "prev", "summary": "s", "route": "qwen",
                            "reason": "r", "outcome": "accepted", "lead_tokens": 5,  # it measured
                            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 100))})
    _lead_transcript(m, [_asst(now - 300, "o", "ls", _usage(9000, 0, 9000, 9000)),
                         _asst(now - 50, "a", None, _usage(10, 100, 5, 1000)),
                         _asst(now - 40, "b", "mates diff 2", _usage(1, 2, 3, 40))])
    code, _, err = m.run("log-route", "claude-subagent", "survey", "wide", "--model", "haiku", "--for", "abc123")
    assert code == 0, err
    rec = m.log()[-1]
    assert (rec["lead_input"], rec["lead_cache_write"], rec["lead_output"]) == (11, 102, 8)
    assert (rec["lead_tokens"], rec["lead_cache_read"]) == (121, 1040)
    assert (rec["model"], rec["for_task"]) == ("haiku", "abc123")
    assert m.run("log-route", "claude-self", "s2", "r2")[0] == 0  # the next row starts after this one
    assert m.log()[-1]["lead_tokens"] == 0 and "model" not in m.log()[-1]


def test_log_route_without_a_transcript_logs_no_cost(m):
    assert m.run("log-route", "claude-self", "s", "r")[0] == 0
    assert m.log()[-1].get("lead_tokens") is None


def test_wait_reports_a_stalled_qwen(m):
    m.on_enter_creates_session("ses_1")
    m.send()
    old = time.time() - 2600
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = old
    session.save(str(m.root), st)
    m.msg("ses_1", "user", old + 1)
    m.msg("ses_1", "assistant", old + 5, completed_s=old + 6, finish="tool-calls")  # the newest: 43 min old
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    code, out, _ = m.run("wait", 1, "--timeout", "5")
    assert (code, out) == (0, "stalled\n")


def test_wait_is_not_stalled_while_opencode_still_writes(m):
    m.on_enter_creates_session("ses_1")
    m.send()
    old = time.time() - 2600
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = old
    session.save(str(m.root), st)
    m.msg("ses_1", "user", old + 1)
    m.msg("ses_1", "assistant", time.time() - 60, completed_s=time.time() - 59, finish="tool-calls")
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    assert m.run("wait", 1, "--timeout", "0.3")[1] == "timeout\n"


def test_log_survives_lines_that_are_not_objects(m):
    import logrec
    logrec.append(cli.LOG, {"repo": "/x", "task_id": "a", "summary": "good", "route": "qwen", "reason": "r",
                            "outcome": "accepted"})
    with open(cli.LOG, "a") as f:
        f.write("[1, 2]\n\"str\"\n5\nnull\nnot json\n")
    code, out, err = m.run("log")
    assert code == 0, err
    assert "good" in out


# --- Qwen work the lead finishes and merges (owner decision, 2026-11-18: a distinct outcome): it
# was logged as escalated (discard's default), so the retro counted partly successful Qwen work
# as failure and its lessons pushed leads away from Qwen. discard --fixed logs accepted-with-fixes.

def test_discard_fixed_logs_accepted_with_fixes(m):
    m.send()
    assert m.run("diff", 1)[0] == 0  # --fixed needs the diff read in full
    assert m.run("discard", 1, "--fixed", "--share", "70")[0] == 0
    (rec,) = m.log()
    assert rec["outcome"] == "accepted-with-fixes" and rec["route"] == "qwen" and rec["qwen_share"] == 70


# --- how much of a task Qwen did (owner rule, 2026-11-18: assign a completion percentage, weighed by
# difficulty): qwen_share, 0-100, the share of the task's work Qwen completed, weighting each
# part by how hard it was. merge logs 100; discard --fixed must give it; an escalation may.

def test_discard_fixed_needs_a_share(m):
    m.send()
    code, _, err = m.run("discard", 1, "--fixed")
    assert code != 0 and "--share" in err and m.task() is not None


@pytest.mark.parametrize("bad", ["-5", "101", "lots"])
def test_share_must_be_a_percentage(m, bad):
    m.send()
    code, _, _ = m.run("discard", 1, "--fixed", "--share", bad)
    assert code != 0 and m.task() is not None


def test_merge_logs_a_full_share_and_an_escalation_may_give_one(m):
    m.send()
    _checked_and_diffed(m)
    assert m.run("merge", 1)[0] == 0
    assert m.log()[-1]["qwen_share"] == 100
    m.send("next")
    assert m.run("discard", 1, "--share", "20")[0] == 0
    assert (m.log()[-1]["outcome"], m.log()[-1]["qwen_share"]) == ("escalated", 20)


def test_discard_fixed_and_failed_together_refused(m):
    m.send()
    code, _, err = m.run("discard", 1, "--fixed", "--failed")
    assert code != 0 and m.task() is not None


def test_the_lead_runs_on_its_pane_theme_when_bin_mates_names_one(m, monkeypatch):
    """Prompt bar = title colour (Wai, 2026-11-18): bin/mates names a theme of its own,
    pane-<its pid>, like the claude() wrapper in ~/.zshrc; anything else is ignored."""
    monkeypatch.setenv("MATES_PANE_THEME", "pane-4242")
    argv = cli._claude_argv(m.root, [], [])
    assert json.loads(_after(argv, "--settings"))["theme"] == "custom:pane-4242"
    monkeypatch.setenv("MATES_PANE_THEME", 'x", "permissions": {}')
    assert list(json.loads(_after(cli._claude_argv(m.root, [], []), "--settings"))) == ["hooks"]


def test_an_older_bin_mates_parent_gets_a_pane_theme_made(m, monkeypatch, tmp_path):
    """A bin/mates started before it named a theme relaunches through this launch on /restart."""
    monkeypatch.delenv("MATES_PANE_THEME", raising=False)
    monkeypatch.setattr(cli.os, "getppid", lambda: 4243)
    real = cli.Path.read_bytes
    monkeypatch.setattr(cli.Path, "read_bytes", lambda self: b"bash\0/home/x/bin/mates\0"
                        if str(self) == "/proc/4243/cmdline" else real(self))
    argv = cli._claude_argv(m.root, [], [])
    assert json.loads(_after(argv, "--settings"))["theme"] == "custom:pane-4243"
    assert (Path.home() / ".claude" / "themes" / "pane-4243.json").exists()
    monkeypatch.setattr(cli.os, "getppid", lambda: 1)  # not bin/mates: no theme
    assert "theme" not in json.loads(_after(cli._claude_argv(m.root, [], []), "--settings"))


def test_a_lead_gets_the_log_reminder_and_the_ceo_does_not(m, monkeypatch):
    monkeypatch.delenv("MATES_PANE_THEME", raising=False)
    monkeypatch.setattr(cli.os, "getppid", lambda: 1)
    given = json.loads(_after(cli._claude_argv(m.root, [], []), "--settings"))
    (hook,) = given["hooks"]["UserPromptSubmit"][0]["hooks"]
    assert hook["command"].endswith("/mates/logremind.py 2>/dev/null || true")
    assert hook["timeout"] <= 5
    assert "--settings" not in cli._claude_argv(m.root, [], [], "MATES_CEO=1", "p")


def test_send_and_answer_refocus_the_lead(m):
    """owner rule, 2026-11-18: after using a Qwen pane, always refocus the Leader pane so the tmux titles are accurate."""
    m.lead_pane("%0")
    m.send("FOCUS task")
    assert m.tmux_calls()[-1] == "select-pane -t %0"
