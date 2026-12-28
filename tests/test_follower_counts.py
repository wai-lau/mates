"""Two fixes from the daily retro for 12-07: `mates followers` takes off the followers still open in
every repo (8 were open across three repos against a max of 4), and a follower's close always
carries its worker tokens (a number, or "unmeasured")."""
import time
from datetime import UTC, datetime

import pytest

import cli
import logrec
import panes
import usage
from cli_harness import Mates, _env  # noqa: F401  (_env is an autouse fixture)

NOW = 1_800_000_000.0


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


@pytest.fixture
def four(monkeypatch):
    """The switch on, with a max of 4 (20 % used, 80 h to the reset, 5-hour window at 10 %)."""
    reset = datetime.fromtimestamp(NOW + 80 * 3600, UTC).isoformat()
    data = {"usage": {"seven_day": {"utilization": 20, "resets_at": reset},
                      "five_hour": {"utilization": 10, "resets_at": reset}}}
    h = usage.headroom(data, NOW)
    assert (h["on"], h["followers"]) == (True, usage.NO_LIMIT)
    h["followers"] = 4  # these tests count against a capped max, as at partial room
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(h))


def _ts(ago_s):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago_s))


def _start(repo, task_id, ago_s=600):
    logrec.write(cli.LOG, {"repo": f"/src/{repo}", "task_id": task_id, "summary": "s",
                           "reason": "r", "route": "claude-subagent", "outcome": "started",
                           "ts": _ts(ago_s)})


def _close(repo, for_task):
    logrec.write(cli.LOG, {"repo": f"/src/{repo}", "task_id": for_task + "-end", "summary": "e",
                           "reason": "r", "route": "claude-subagent", "outcome": "accepted",
                           "for_task": for_task, "worker_tokens": 5000, "ts": _ts(60)})


# --- 1. followers counted across repos ---------------------------------------------------

def test_followers_takes_off_the_open_followers_of_every_repo(m, four):
    _start("warrz", "a")
    _start("monitoring", "b")
    code, out, _ = m.run("followers")
    assert code == 0
    assert "2 more may start now (up to 4 at once; 2 open: monitoring 1 (b), warrz 1 (a))" in out


def test_followers_exits_1_when_the_open_ones_fill_the_max(m, four):
    for i, repo in enumerate(["warrz", "warrz", "monitoring", "mates"]):
        _start(repo, f"t{i}")
    code, out, _ = m.run("followers")
    assert code == 1
    taken = "off (every slot taken: 4 open: warrz 2 (t0, t1), mates 1 (t3), monitoring 1 (t2))"
    assert taken in out


def test_followers_never_goes_below_zero(m, four):
    for i in range(6):
        _start("warrz", f"t{i}")
    code, out, _ = m.run("followers")
    assert code == 1 and "every slot taken: 6 open: warrz 6 (t0, t1, t2, t3, t4, t5)" in out


def test_a_closed_follower_frees_its_slot(m, four):
    _start("warrz", "a")
    _close("warrz", "a")
    code, out, _ = m.run("followers")
    assert code == 0 and "4 more may start now (up to 4 at once; none open)" in out


def test_a_start_older_than_a_day_holds_no_slot(m, four):
    _start("warrz", "old", ago_s=25 * 3600)
    _start("warrz", "new", ago_s=23 * 3600)
    code, out, _ = m.run("followers")
    assert code == 0 and "3 more may start now" in out and "1 open: warrz 1 (new)" in out


def test_followers_off_still_names_the_open_ones(m, monkeypatch):
    monkeypatch.setattr(usage, "read", lambda *a, **k: {"on": False, "why": "no usable usage data"})
    _start("warrz", "a")
    code, out, _ = m.run("followers")
    assert code == 1 and "Claude followers off (1 open: warrz 1 (a))" in out


def test_follower_slots_leaves_headroom_untouched(m, four):
    _start("warrz", "a")
    h = usage.read()
    slots = panes.follower_slots(h)
    assert (h["followers"], slots["max"], slots["followers"]) == (4, 4, 3)


# --- 2. worker tokens on a follower close ------------------------------------------------

def _started_id(m):
    assert m.run("log-route", "claude-subagent", "task, haiku", "r", "--outcome", "started",
                 "--model", "haiku")[0] == 0
    return m.log()[-1]["task_id"]


def test_a_follower_close_without_tokens_is_logged_unmeasured(m, four):
    tid = _started_id(m)
    code, _, err = m.run("log-route", "claude-subagent", "done", "r", "--for", tid)
    assert code == 0 and "completion notice" in err and "--worker-tokens" in err
    assert m.log()[-1]["worker_tokens"] == "unmeasured"


@pytest.mark.parametrize(("outcome", "logged"), [
    ("accepted", "unmeasured"), ("accepted-with-fixes", "unmeasured"),
    ("failed", 0), ("withdrawn", 0)])  # one that never ran did use none
def test_zero_tokens_on_accepted_follower_work_is_unmeasured(m, four, outcome, logged):
    tid = _started_id(m)
    code, _, err = m.run("log-route", "claude-subagent", "done", "r", "--for", tid,
                         "--worker-tokens", "0", "--outcome", outcome)
    assert code == 0 and ("completion notice" in err) == (logged == "unmeasured")
    assert m.log()[-1]["worker_tokens"] == logged


def test_a_follower_close_with_tokens_logs_them_quietly(m, four):
    tid = _started_id(m)
    code, _, err = m.run("log-route", "claude-subagent", "done", "r", "--for", tid,
                         "--worker-tokens", "94210")
    assert code == 0 and "completion notice" not in err and "almost certainly" not in err
    assert m.log()[-1]["worker_tokens"] == 94210


def test_a_start_row_gets_no_tokens_field(m, four):
    _started_id(m)
    assert "worker_tokens" not in m.log()[-1]


def test_a_follower_close_without_tokens_can_say_why(m, four):
    tid = _started_id(m)
    code, _, err = m.run("log-route", "claude-subagent", "done", "r", "--for", tid,
                         "--checked", "suite",
                         "--tokens-why", "the notice gave no count")
    assert code == 0 and "--tokens-why" not in err
    row = m.log()[-1]
    assert (row["worker_tokens"], row["tokens_why"]) == ("unmeasured", "the notice gave no count")
    tid = _started_id(m)
    err = m.run("log-route", "claude-subagent", "done2", "r", "--for", tid, "--checked", "suite")[2]
    assert "--tokens-why" in err and "tokens_why" not in m.log()[-1]


def test_a_follower_start_after_hours_of_work_is_marked_long(m, four):
    """The retro for 12-18: a start carried 5.07M lead tokens with no long_window mark."""
    logrec.write(cli.LOG, {"repo": str(m.root), "task_id": "old000000000", "summary": "s",
                           "reason": "r", "route": "claude-self", "outcome": "accepted",
                           "lead_tokens": 5, "lead_measure": "since the previous row",
                           "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                               time.gmtime(time.time() - 7200))})
    _started_id(m)
    assert m.log()[-1].get("long_window") is True


def test_a_long_follower_run_is_not_flagged_on_its_own_close(m, four):
    """A close measured from its own start row spans the follower's run, not other work."""
    tid = _started_id(m)
    rows = m.log()
    rows[-1]["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 7200))
    rows[-1]["lead_tokens"] = 1
    cli.LOG.write_text("".join(__import__("json").dumps(r) + "\n" for r in rows))
    err = m.run("log-route", "claude-subagent", "done", "r", "--for", tid, "--checked", "suite",
                "--worker-tokens", "5")[2]
    assert "long_window" not in m.log()[-1] and "h of the lead's work" not in err


def test_tokens_why_with_a_count_warns(m, four):
    tid = _started_id(m)
    err = m.run("log-route", "claude-subagent", "done", "r", "--for", tid, "--checked", "suite",
                "--worker-tokens", "5", "--tokens-why", "x")[2]
    assert "--tokens-why goes with" in err and "tokens_why" not in m.log()[-1]


def test_a_slot_that_is_only_kept_is_not_called_taken():
    """The retro for 2026-12-27: "every slot taken: none open; kept for ..." contradicts itself."""
    h = {"on": True, "followers": 0, "max": 1, "open": {}, "kept": ["WRZ"]}
    assert usage.closed_why(h) == "no slot for this work: kept for WRZ, which Wai puts first"
    h["open"] = {"app": ["t1"]}
    assert usage.closed_why(h).startswith("every slot taken: 1 open: app 1 (t1); kept for WRZ")
