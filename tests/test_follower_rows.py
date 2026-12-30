"""Three fixes from the daily retro to how Claude follower rows are logged: a follower start needs
a free slot, the open starts are named by id (and `mates log` lists every repo's), and a start
records its model, which its close checks or copies."""
import time
from datetime import UTC, datetime

import pytest

import cli
import logrec
import usage
from cli_harness import Mates, _env  # noqa: F401  (_env is an autouse fixture)

NOW = 1_800_000_000.0


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


def _switch(monkeypatch, used, hours, five=10):
    """usage.read gives the headroom for `used` % of the week with `hours` to the reset."""
    reset = datetime.fromtimestamp(NOW + hours * 3600, UTC).isoformat()
    data = {"usage": {"seven_day": {"utilization": used, "resets_at": reset},
                      "five_hour": {"utilization": five, "resets_at": reset}}}
    h = usage.headroom(data, NOW)
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(h))
    return h


@pytest.fixture
def four(monkeypatch):
    """The switch on, with a max of 4."""
    h = _switch(monkeypatch, 20, 80)
    assert h["followers"] == usage.NO_LIMIT
    h["followers"] = 4  # a capped max, as at partial room
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(h))


def _start(repo, task_id, model=None, ago_s=600):
    rec = {"repo": f"/src/{repo}", "task_id": task_id, "summary": "s", "reason": "r",
           "route": "claude-subagent", "outcome": "started",
           "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago_s))}
    if model:
        rec["model"] = model
    logrec.write(cli.LOG, rec)


def _log_start(m, *extra):
    return m.run("log-route", "claude-subagent", "task", "r", "--why", "load",
                 "--outcome", "started", *extra)


# --- 1. a follower start needs a free slot ------------------------------------------------

def test_a_start_is_refused_while_followers_are_off(m, monkeypatch):
    monkeypatch.setattr(usage, "read", lambda *a, **k: {"on": False, "why": "no usable usage data"})
    code, _, err = _log_start(m, "--model", "haiku")
    assert code != 0 and "no usable usage data" in err and "Qwen" in err and "yourself" in err
    assert m.log() == []


def test_a_start_is_refused_when_open_starts_take_every_slot(m, four):
    for i in range(4):
        _start("warrz", f"t{i}")
    code, _, err = _log_start(m, "--model", "haiku")
    assert code != 0 and "every slot taken" in err and "t3" in err and "Qwen" in err
    assert len(m.log()) == 4


def test_a_start_is_refused_on_day_1(m, monkeypatch):
    assert _switch(monkeypatch, 0, 150)["followers"] == 0
    code, _, err = _log_start(m, "--model", "haiku")
    assert code != 0 and "day 1" in err and m.log() == []


def test_an_endgame_with_no_room_says_off_window_full_first(m, monkeypatch):
    assert _switch(monkeypatch, 99.6, 1.5)["followers"] == 0
    code, out, _ = m.run("followers")
    assert code == 1
    assert out.startswith(usage.QWEN + "Claude followers off (window full)")
    assert "spend what is left at will" not in out


def test_every_slot_taken_says_off_not_on(m, monkeypatch):
    h = _switch(monkeypatch, 90, 2)  # the endgame, the switch on
    h["followers"] = 4  # capped, so four open starts take every slot
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(h))
    for i in range(4):
        _start("warrz", f"t{i}")
    out = m.run("followers")[1]
    assert out.startswith(usage.QWEN + "Claude followers off (every slot taken: 4 open: warrz 4 (")
    assert "Turbo mode" not in out


# --- 2. the open starts by id -------------------------------------------------------------

def test_followers_names_each_open_start_by_id(m, four):
    _start("warrz", "6710e3362ea9")
    _start("spire", "754caf048160")
    out = m.run("followers")[1]
    assert "2 open: spire 1 (754caf048160), warrz 1 (6710e3362ea9)" in out


def test_log_lists_the_open_starts_of_every_repo(m):
    _start("warrz", "6710e3362ea9")
    _start("spire", "754caf048160")
    last = m.run("log")[1].strip().splitlines()[-1]
    assert "not closed" in last and "warrz 6710e3362ea9" in last and "spire 754caf048160" in last


def test_log_lists_a_start_too_old_for_the_follower_count(m, four):
    """A start past the 24 h window holds no slot in `mates followers`, but `mates log` still
    lists it, so a dropped follower's row can be closed."""
    _start("warrz", "0ld5ad000000", ago_s=3 * 86400)
    assert "none open" in m.run("followers")[1]
    last = m.run("log")[1].strip().splitlines()[-1]
    assert "not closed" in last and "warrz 0ld5ad000000" in last


# --- 3. the model at start ----------------------------------------------------------------

def test_a_start_needs_a_model_and_records_it(m, four):
    code, _, err = _log_start(m)
    assert code != 0 and "--model" in err and m.log() == []
    assert _log_start(m, "--model", "sonnet")[0] == 0
    assert m.log()[-1]["model"] == "sonnet"


def test_a_close_naming_another_model_warns_with_both(m, four):
    _start("r", "abc", model="haiku")
    code, _, err = m.run("log-route", "claude-subagent", "done", "r", "--for", "abc",
                         "--model", "opus", "--worker-tokens", "100")
    assert code == 0 and "opus" in err and "haiku" in err and "abc" in err
    assert m.log()[-1]["model"] == "opus"


def test_a_close_without_model_takes_the_starts(m, four):
    _start("r", "abc", model="haiku")
    code, _, err = m.run("log-route", "claude-subagent", "done", "r", "--for", "abc",
                         "--worker-tokens", "100")
    assert code == 0 and "was logged with" not in err
    assert m.log()[-1]["model"] == "haiku"


# --- why no follower may start (the retro for 2026-12-29) ----------------------------------

def _head(used, five, days=6.0):
    """headroom() `days` into the week."""
    now = time.time()
    reset = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now + (7 - days) * 86400))
    return usage.headroom({"usage": {"seven_day": {"utilization": used, "resets_at": reset},
                                     "five_hour": {"utilization": five}}}, now)


def test_too_little_room_under_the_line_is_not_called_a_full_window():
    why = usage.closed_why(_head(80.2, 8))  # the line is at 81.4
    assert "window full" not in why and "1.2% under the line at 81.4%" in why
    assert "needs 1.7% under it" in why


def test_over_the_line_says_by_how_much():
    assert "3.6% over the line at 81.4%" in usage.closed_why(_head(85, 8))


def test_a_full_5_hour_window_is_named_as_the_reason():
    why = usage.closed_why(_head(20, 85))
    assert "5-hour window is too full: 85% used" in why and "81% or less" in why


@pytest.mark.parametrize("five", [0, 25, 40, 60, 75, 81])
def test_the_room_it_asks_for_is_what_the_switch_needs(five):
    line = usage.RESERVE * 6 / 7
    need = float(usage.closed_why(_head(line, five)).split("needs ")[1].split("%")[0])
    assert _head(line - need, five)["on"]
    assert not _head(line - need + 0.15, five)["on"]


def test_the_highest_5_hour_use_it_names_still_allows_one():
    assert _head(0, 81)["on"] and not _head(0, 82)["on"]
