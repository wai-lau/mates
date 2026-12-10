"""Panes, housekeeping and the log, and `mates add` evening out the Qwen panes."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import json
import time

import pytest

import cli
import session

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, IDLE_FOOTER, SPIN_FOOTER, _asst, _capture, _checked_and_diffed, _iso, _lead_window, _q, _usage, _used_screen, _wt
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


def test_add_then_restore_has_two(m):
    _lead_window(m, "%2", ["%0 0 100 200 0 50", "%1 101 99 200 0 50"])
    code, out, err = m.run("add")
    assert code == 0, err
    calls = m.tmux_calls()
    split = next(c for c in calls if c.startswith("split-window"))
    assert split.startswith(f"split-window -d -v -P -F #{{pane_id}} -t %1 -c {m.root} ")  # below the bottom one
    assert f"QWEN_ROOT={_wt(str(m.root), 2)}" in split
    assert f"set-option -p -t %2 @mates {m.key}:2" in calls
    assert calls.index(f"set-option -p -t %2 @mates {m.key}:2") < calls.index("wait-for -S mates-go-%2")
    assert (m.root / ".claude/worktrees/mates-qwen-2").is_dir() and "pane 2" in out
    st = m.state()
    assert [(q["n"], q["closed"]) for q in st["qwens"]] == [(1, False), (2, False)]
    for q in st["qwens"]:  # a restore brings back the panes that hold an open task
        q["task"] = {"id": f"t{q['n']}"}
    plan = cli.launch_plan(st, str(m.root), False, [])
    assert [q["n"] for q in plan["qwens"]] == [1, 2]


def test_add_reuses_closed(m):
    st = m.state()
    st["qwens"] += [_q(str(m.root), 3, closed=True), _q(str(m.root), 2, closed=True)]
    session.save(str(m.root), st)
    _lead_window(m, "%5", ["%0 0 100 200 0 50", "%1 101 99 200 0 50"])
    assert m.run("add")[0] == 0
    by_n = {q["n"]: q["closed"] for q in m.state()["qwens"]}
    assert by_n == {1: False, 2: False, 3: True}
    assert (m.root / ".claude/worktrees/mates-qwen-2").is_dir()
    assert not (m.root / ".claude/worktrees/mates-qwen-3").exists()
    # a pane that is gone counts as closed: its entry is the one reused
    m.no_panes()
    _lead_window(m, "%6", ["%0 0 100 200 0 50"])
    assert m.run("add")[0] == 0
    calls = m.tmux_calls()
    assert [c for c in calls if c.startswith("split-window")][-1].startswith(
        "split-window -d -h -P -F #{pane_id} -t %0 -l 50% ")
    assert f"set-option -p -t %6 @mates {m.key}:1" in calls
    assert {q["n"]: q["closed"] for q in m.state()["qwens"]} == {1: False, 2: True, 3: True}


def test_add_no_room_message(m):
    _lead_window(m, "%2", ["%0 0 100 200 0 50", "%1 101 99 200 0 50"])
    (m.t / "noroom").write_text("")
    before = m.state()
    code, out, err = m.run("add")
    assert code != 0
    assert err.strip() == "mates: no room for another Qwen pane: widen the window or close a pane"
    assert m.state() == before
    assert not (m.root / ".claude/worktrees/mates-qwen-2").exists()
    assert "mates/qwen-2" not in m.git("branch", "--list")
    assert not [c for c in m.tmux_calls() if c.startswith(("set-option", "wait-for"))]


def test_remove_refuses_dirty(m):
    (m.wt / "a.txt").write_text("qwen's unmerged work\n")
    code, _, err = m.run("remove", 1)
    assert code != 0 and "a.txt" in err and "--force" in err and "mates add" in err
    assert (m.wt / "a.txt").read_text() == "qwen's unmerged work\n"
    assert [(q["n"], q["closed"]) for q in m.state()["qwens"]] == [(1, True)]  # closed, kept: add reopens it
    assert m.git("branch", "--list", "mates/qwen-1") != ""


def _qwen_writes_while_alive(m):
    """Qwen stand-in: while pane %1 is open, any tmux call lets it write late.py."""
    hook = m.t / "on-any"
    hook.write_text(f"""#!/bin/sh
grep -q '^%1	' '{m.t}/panes' 2>/dev/null && echo 'late = 1' > '{m.wt}/late.py'
exit 0
""")
    hook.chmod(0o755)


def test_remove_never_deletes_late_writes(m):
    _qwen_writes_while_alive(m)
    code, _, err = m.run("remove", 1)  # clean when asked, but Qwen writes until its pane is gone
    assert code != 0 and "late.py" in err
    assert (m.wt / "late.py").read_text() == "late = 1\n"
    (m.t / "on-any").unlink()
    m.pane("%1", 1)
    _qwen_writes_while_alive(m)
    (m.wt / "late.py").unlink()
    code, out, err = m.run("remove", 1, "--force")
    assert code == 0, err
    (ref,) = m.git("for-each-ref", "--format=%(refname)", "refs/mates/discarded/").splitlines()
    assert m.git("show", f"{ref}:late.py") == "late = 1" and not m.wt.exists()


def test_remove_refuses_open_task(m):
    m.send()
    code, _, err = m.run("remove", 1)
    assert code != 0 and "open task" in err and m.task() is not None


def test_remove_force_snapshots(m):
    m.send()
    (m.wt / "a.txt").write_text("a bad try\n")
    (m.wt / "junk.py").write_text("j = 1\n")
    code, out, err = m.run("remove", 1, "--force")
    assert code == 0, err
    (ref,) = m.git("for-each-ref", "--format=%(refname)", "refs/mates/discarded/").splitlines()
    assert ref in out
    assert m.git("show", f"{ref}:a.txt") == "a bad try" and m.git("show", f"{ref}:junk.py") == "j = 1"
    assert not m.wt.exists()
    assert "mates-qwen-1" not in m.git("worktree", "list")
    assert m.git("branch", "--list", "mates/qwen-1") == ""
    assert "kill-pane -t %1" in m.tmux_calls()
    assert m.state()["qwens"] == []
    assert [r["outcome"] for r in m.log()] == ["failed"]


def test_remove_is_only_drop(m):
    st = m.state()
    st["qwens"] = []
    session.save(str(m.root), st)  # a save without the entry keeps it
    assert [q["n"] for q in m.state()["qwens"]] == [1]
    m.no_panes()
    m.lead_pane()
    assert m.run("wait", 1, "--timeout", "5")[1] == "dead\n"  # a gone pane is marked closed, never dropped
    assert [(q["n"], q["closed"]) for q in m.state()["qwens"]] == [(1, True)]
    code, out, err = m.run("remove", 1)
    assert code == 0, err
    assert m.state()["qwens"] == [] and not m.wt.exists()
    assert m.git("branch", "--list", "mates/qwen-1") == ""
    # a leftover folder git does not know: refused as unreadable, removed with --force
    left = m.root / ".claude/worktrees/mates-qwen-2"
    (left / "sub").mkdir(parents=True)
    (left / "sub" / "f").write_text("x\n")
    st = m.state()
    st["qwens"].append(_q(str(m.root), 2, closed=True))
    session.save(str(m.root), st)
    code, _, err = m.run("remove", 2)
    assert code != 0 and "--force" in err and left.exists()
    assert m.run("remove", 2, "--force")[0] == 0
    assert not left.exists() and m.state()["qwens"] == []


def test_list_shows_failed_pane(m):
    m.send()
    (m.wt / "a.txt").write_text("b\n")
    m.no_panes()
    m.pane("%1", 1, failed=True)
    st = m.state()
    st["qwens"].append(_q(str(m.root), 2, closed=True))
    session.save(str(m.root), st)
    code, out, err = m.run("list")
    assert code == 0, err
    header, row1, row2 = out.splitlines()
    assert header.split()[:4] == ["n", "pane", "branch", "dirty"]
    t = m.task()
    assert row1.split()[:5] == ["1", "%1", "failed", "mates/qwen-1", "yes"] and t["id"] in row1
    assert row1.split()[-1] == "no"
    assert row2.split()[:4] == ["2", "-", "mates/qwen-2", "no"] and row2.endswith("yes")
    assert m.state()["qwens"][0]["closed"] is False  # failed is not gone


def test_list_after_window_gone_keeps_restore(m):
    """Final review I3: after a reboot (no tmux panes at all, no lead), `mates list` is
    read-only, and the next restore still brings back every open entry that holds a task."""
    st = m.state()
    st["qwens"][0]["task"] = {"id": "t1"}
    st["qwens"].append(_q(str(m.root), 2, task={"id": "t2"}))
    session.save(str(m.root), st)
    m.no_panes()
    before = (session.STATE_DIR / f"{m.key}.json").read_bytes()
    code, out, err = m.run("list")
    assert code == 0, err
    assert (session.STATE_DIR / f"{m.key}.json").read_bytes() == before  # list saves nothing
    plan = cli.launch_plan(m.state(), str(m.root), False, [])
    assert [q["n"] for q in plan["qwens"]] == [1, 2]


def test_gone_pane_closed_only_while_lead_lives(m):
    m.send()
    m.no_panes()  # the whole window is gone: not Wai closing one pane
    assert m.run("wait", 1, "--timeout", "5")[1] == "dead\n"
    assert m.state()["qwens"][0]["closed"] is False
    code, _, err = m.run("send", 1, "--reason", "r", "task")
    assert code != 0 and "gone" in err and m.state()["qwens"][0]["closed"] is False
    m.lead_pane()  # the lead is up and pane 1 is not: Wai closed it
    assert m.run("wait", 1, "--timeout", "5")[1] == "dead\n"
    assert m.state()["qwens"][0]["closed"] is True


def test_log_filters(m):
    import logrec
    root = str(m.root.resolve())
    for repo, route, outcome, summary in ((root, "qwen", "accepted", "alpha"), (root, "claude-self", "accepted", "beta"),
                                          ("/x/other", "qwen", "escalated", "gamma"), (root, "qwen", "sent-back", "delta")):
        logrec.append(cli.LOG, {"repo": repo, "task_id": summary[:2], "summary": summary, "route": route,
                                "reason": "r", "outcome": outcome})

    def shown(*args):
        code, out, err = m.run("log", *args)
        assert code == 0, err
        return [line.split()[-1] for line in out.splitlines()[1:]]

    assert shown() == ["alpha", "beta", "gamma", "delta"]
    assert shown("--route", "qwen") == ["alpha", "gamma", "delta"]
    assert shown("--route", "qwen", "--outcome", "accepted") == ["alpha"]
    assert shown("--repo") == ["alpha", "beta", "delta"]
    assert shown("--repo", "/x/other") == ["gamma"]
    assert m.run("log", "--route", "gpt")[0] != 0


def test_log_route_appends(m):
    code, out, err = m.run("log-route", "claude-self", "rename the helper", "divergent outcomes")
    assert code == 0, err
    code, _, err = m.run("log-route", "claude-subagent", "survey", "wide read", "--outcome", "escalated")
    assert code == 0, err
    a, b = m.log()
    assert (a["route"], a["summary"], a["reason"], a["outcome"], a["repo"]) == \
        ("claude-self", "rename the helper", "divergent outcomes", "accepted", str(m.root.resolve()))
    assert (b["route"], b["outcome"]) == ("claude-subagent", "escalated")
    assert len(a["task_id"]) == 12 and a["task_id"] != b["task_id"] and a["task_id"] in out
    assert m.run("log-route", "qwen", "s", "r")[0] != 0  # qwen lines come from the pane commands
    assert len(m.log()) == 2


def test_lead_tokens_counts_only_this_pane(tmp_path):
    now = time.time()
    lines = [
        _asst(now - 100, "old", "mates send 1 --reason r 'x'", _usage(1000, 0, 0, 0)),  # before since
        _asst(now, "m1", None, _usage(10, 100, 2, 1000)),  # one API message in two entries:
        _asst(now, "m1", "mates send 1 --reason 'clear' \"fix a.txt\"", _usage(10, 100, 5, 1000)),  # counted once
        _asst(now + 1, "m2", "mates diff 2", _usage(999, 0, 0, 0)),  # another pane
        _asst(now + 2, "m3", "mates check 12 -- true", _usage(999, 0, 0, 0)),  # pane 12, not 1
        _asst(now + 3, "m4", "ls -la", _usage(999, 0, 0, 0)),
        _asst(now + 4, "m5", "xmates send 1 y", _usage(999, 0, 0, 0)),
        _asst(now + 5, "m6", "until bin/mates wait 1; do :; done", _usage(1, 2, 3, 40), tool="Monitor"),
        _asst(now + 6, "m7", "cd /r && mates check 1 -- pytest -q", _usage(4, 0, 6, 0)),
        {"type": "user", "timestamp": _iso(now + 7), "message": {"content": "mates send 1 z"}},
    ]
    p = tmp_path / "t.jsonl"
    p.write_text("".join(json.dumps(x) + "\n" for x in lines) + "not json\n")
    assert session.lead_tokens(p, 1, now - 50) == (10 + 100 + 5 + 1 + 2 + 3 + 4 + 6, 1000 + 40)
    assert session.lead_tokens(p, 2, now - 50) == (999, 0)
    assert session.lead_tokens(tmp_path / "missing.jsonl", 1, 0) == (0, 0)


def test_log_line_has_cost_fields(m):
    import http.server
    import threading

    class PS(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"models": [{"name": "qwen-x:latest", "model": "qwen-x:latest"}]}).encode()
            self.send_response(200 if self.path == "/api/ps" else 404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), PS)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        (m.t / "host").write_text(f"127.0.0.1:{srv.server_address[1]}\n")
        now = time.time()
        d = session.PROJECTS_DIR / m.key
        d.mkdir(parents=True)
        m.on_enter_creates_session("ses_1")
        m.send()
        t0 = m.task()["attempt_ts"]
        assert m.state()["qwens"][0]["lead_since"] == pytest.approx(t0, abs=1)  # the window opens at the send
        (d / "lead-sid.jsonl").write_text("".join(json.dumps(x) + "\n" for x in [
            {"type": "custom-title", "customTitle": "mates repo"},
            _asst(t0 - 100, "m0", "mates wait 1", _usage(5000, 0, 5000, 0)),  # before the send: not this attempt
            _asst(t0 + 1, "m1", "mates send 1 --reason r 'fix a.txt'", _usage(10, 100, 5, 1000)),
            _asst(t0 + 2, "m2", "mates diff 2", _usage(999, 0, 0, 0)),
            _asst(t0 + 3, "m3", "mates check 1 -- true", _usage(1, 2, 3, 40))]))
        m.msg("ses_1", "assistant", t0 - 50, completed_s=t0 - 49, finish="stop", tokens=(1000, 1000))  # earlier
        m.msg("ses_1", "user", t0 + 0.5)
        m.msg("ses_1", "assistant", t0 + 1, completed_s=t0 + 3, finish="tool-calls", tokens=(100, 20))
        m.msg("ses_1", "assistant", t0 + 4, completed_s=t0 + 6, finish="stop", tokens=(50, 5))
        _checked_and_diffed(m)
        assert m.run("merge", 1)[0] == 0
        (rec,) = m.log()
        assert rec["worker_tokens"] == 175
        assert rec["worker_wall_s"] == pytest.approx(6.0, abs=0.11)
        assert rec["answered_by"] == ["qwen-x:latest"]
        assert (rec["lead_tokens"], rec["lead_cache_read"]) == (115 + 6, 1040)
        assert (rec["lead_input"], rec["lead_cache_write"], rec["lead_output"]) == (11, 102, 8)
        assert rec["lead_tokens"] == rec["lead_input"] + rec["lead_cache_write"] + rec["lead_output"]
        assert (rec["pane"], rec["questions"], rec["tree"], rec["full_diff_read"]) == (1, [], rec["tree"], True)
        assert m.state()["qwens"][0]["lead_since"] >= now
        # no server: answered_by is null; the lead's earlier commands were counted already
        (m.t / "host").unlink()
        m.on_enter_creates_session("ses_2")  # the next task's session: ses_1's tokens are not counted again
        m.send("next")
        st = m.state()  # the next attempt starts after the first one's (fake, future-dated) replies
        st["qwens"][0]["task"]["attempt_ts"] = t0 + 10
        st["qwens"][0]["lead_since"] = t0 + 10
        session.save(str(m.root), st)
        assert m.run("discard", 1, "--share", "0")[0] == 0
        rec2 = m.log()[-1]
        assert rec2["answered_by"] is None and (rec2["lead_tokens"], rec2["lead_cache_read"]) == (0, 0)
        assert rec2["worker_tokens"] == 0 and rec2["outcome"] == "escalated"
    finally:
        srv.shutdown()
        srv.server_close()


# --- `mates add` evens out the Qwen panes (owner rule, 2026-11-16: split the Qwen panes horizontally, not
# vertically: one column of stacked panes). list-panes rows are
# `id left width window_width top height`. With k stacked Qwen panes spanning S rows, each gets
# (S - (k - 1)) // k rows (k - 1 dividers); every Qwen pane but the last is resized (the last
# takes the rest). Under MIN_ROWS (12) a warning says how tall they are and to close one with
# `mates remove N`. A column under 40 wide makes a lead directly left of it give up columns,
# never below ceil(W / 3), never growing.

def _resizes(m):
    return [c for c in m.tmux_calls() if c.startswith("resize-pane")]


def test_add_evens_out_qwen_heights(m):
    _lead_window(m, "%2", ["%0 0 100 200 0 50", "%1 101 99 200 0 30", "%2 101 99 200 31 19"])
    code, out, err = m.run("add")
    assert code == 0, err
    assert _resizes(m) == ["resize-pane -t %1 -y 24"]  # (50 - 1) // 2; the lead is not touched
    assert "under" not in out + err


def test_add_warns_when_the_stack_is_too_short(m):
    st = m.state()
    st["qwens"] += [_q(str(m.root), 2), _q(str(m.root), 3)]
    session.save(str(m.root), st)
    m.pane("%2", 2)
    m.pane("%3", 3)
    _lead_window(m, "%4", ["%0 0 100 200 0 50", "%1 101 99 200 0 13", "%2 101 99 200 14 11",
                           "%3 101 99 200 26 11", "%4 101 99 200 38 12"])
    code, out, err = m.run("add")
    assert code == 0, err
    assert _resizes(m) == ["resize-pane -t %1 -y 11", "resize-pane -t %2 -y 11", "resize-pane -t %3 -y 11"]
    assert "11 rows tall" in out + err and "under 12" in out + err and "mates remove" in out + err


def test_add_evens_only_the_qwen_panes(m):
    """A pane mates does not own (a Claude session, a shell) below the Qwen panes keeps its
    height: the Qwen panes even out over the rows they already span."""
    _lead_window(m, "%2", ["%0 0 100 200 0 50", "%1 101 99 200 0 20", "%2 101 99 200 21 9",
                           "%9 101 99 200 31 19"])
    code, out, err = m.run("add")
    assert code == 0, err
    assert _resizes(m) == ["resize-pane -t %1 -y 14"]  # (30 - 1) // 2; %9 untouched
    assert "under" not in out + err


def test_add_shrinks_the_lead_for_a_40_column_stack(m):
    _lead_window(m, "%2", ["%0 0 170 200 0 50", "%1 171 29 200 0 25", "%2 171 29 200 26 24"])
    code, out, err = m.run("add")
    assert code == 0, err
    assert _resizes(m) == ["resize-pane -t %0 -x 159", "resize-pane -t %1 -y 24"]  # 29 + 11 = 40
    assert "under" not in out + err


def test_add_lead_never_below_a_third_and_warns(m):
    _lead_window(m, "%2", ["%0 0 45 60 0 50", "%1 46 14 60 0 25", "%2 46 14 60 26 24"])
    code, out, err = m.run("add")
    assert code == 0, err
    assert _resizes(m)[0] == "resize-pane -t %0 -x 20"  # ceil(60 / 3)
    assert "39 columns" in out + err and "under 40" in out + err


def test_add_never_grows_a_narrow_lead(m):
    _lead_window(m, "%2", ["%0 0 30 120 0 50", "%1 31 20 120 0 25", "%2 31 20 120 26 24", "%9 52 68 120 0 50"])
    code, out, err = m.run("add")
    assert code == 0, err
    assert not any(c.startswith("resize-pane -t %0") for c in _resizes(m))  # 30 < a third: left alone
    assert "20 columns" in out + err and "under 40" in out + err


def test_add_leaves_scattered_qwen_panes_alone(m):
    """With a pane mates does not own between Qwen panes, resizing one would take rows from
    that pane: nothing is resized, and a pane under 12 rows is reported."""
    _lead_window(m, "%2", ["%0 0 100 200 0 50", "%1 101 99 200 0 15", "%9 101 99 200 16 15",
                           "%2 101 99 200 32 8"])
    code, out, err = m.run("add")
    assert code == 0, err
    assert _resizes(m) == []
    assert "8 rows" in out + err and "under 12" in out + err


def test_wait_idle_needs_two_readings_in_a_row(m):
    """One screen capture can miss the spinner (OpenCode mid-redraw), and on a shared slot the
    database is quiet for minutes between steps: `wait` printed idle while `check` saw the
    pane busy a moment later (human-music, 2026-11-13). Idle must hold on two polls in a row."""
    m.on_enter_creates_session("ses_1")
    m.send()
    old = time.time() - 1000
    st = m.state()
    st["qwens"][0]["task"]["paste_ts"] = old
    session.save(str(m.root), st)
    m.msg("ses_1", "user", old + 1)  # quiet for longer than STALE_S
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))  # the first capture misses the spinner
    spin = m.t / "spin-screen"
    spin.write_text(_used_screen(EMPTY_BOX, SPIN_FOOTER))
    hook = m.t / "on-any"  # from the second capture-pane on, the spinner shows
    hook.write_text(f"""#!/bin/sh
case "$(tail -1 '{m.t}/tmux.log')" in capture-pane*)
  n=$(cat '{m.t}/captures' 2>/dev/null || echo 0); n=$((n+1)); echo $n > '{m.t}/captures'
  [ "$n" -ge 2 ] && cp '{spin}' '{m.t}/capture';;
esac
""")  # the hook runs before the fake prints the capture: read 1 idle, read 2 on the spinner
    hook.chmod(0o755)
    assert m.run("wait", 1, "--timeout", "0.5")[1] == "timeout\n"
