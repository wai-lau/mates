"""One log row per machine restart, written when mates next starts anywhere (offer of 2026-12-16:
a blue screen looked like 9.5 h of unlogged work); the repos that start later join it."""
import threading
import time

import pytest

import boots
import cli
import loadguard
import logrec
from cli_harness import Mates, _env  # noqa: F401  (_env is an autouse fixture)

BOOT = 1797476524


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    m = Mates(tmp_path, monkeypatch, capsys, private_dir)
    (loadguard.PROC / "stat").write_text(f"cpu  1 2 3\nbtime {BOOT}\nprocesses 9\n")
    return m


def _row(m, ts, **more):
    logrec.write(cli.LOG, {"repo": str(m.root), "task_id": "t", "summary": "s", "reason": "r",
                           "route": "claude-self", "outcome": "accepted",
                           "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)), **more})


def _restarts(m):
    return [r for r in m.log() if r.get("event") == "restart"]


def test_a_restart_since_the_last_row_is_logged_once(m):
    _row(m, BOOT - 3600)
    for jitter in (0, 1, -1):  # the boot time read back can move by a second
        (loadguard.PROC / "stat").write_text(f"btime {BOOT + jitter}\n")
        boots.log_restart(str(m.root))
    (r,) = _restarts(m)
    assert r["route"] == "pane"
    assert logrec.epoch(r["ts"]) == BOOT  # dated at the boot, not at mates' start


def _boot(name, at):
    f = loadguard.PROC / "sys/kernel/random/boot_id"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"{name}\n")
    (loadguard.PROC / "stat").write_text(f"btime {at}\n")


def test_a_boot_time_that_drifts_is_still_one_boot(m):
    """One boot of 2026-12-31 read as 20:42, 20:46, 20:49 and 21:12, a row each."""
    for i, drift in enumerate((0, 244, 431, 1838)):
        _row(m, BOOT - 3600, repo=f"/r{i}")
        _boot("one", BOOT + drift)
        boots.log_restart(f"/r{i}")
    (r,) = _restarts(m)
    assert r["repos"] == ["/r0", "/r1", "/r2", "/r3"] and r["boot"] == "one"
    assert logrec.epoch(r["ts"]) == BOOT


def test_two_boots_within_two_minutes_are_two_rows(m):
    """The night of 2027-01-01 had boots at 05:01:48 and 05:03:27."""
    _row(m, BOOT - 3600)
    for name, at in (("one", BOOT), ("two", BOOT + 99)):
        _boot(name, at)
        boots.log_restart(str(m.root))
    assert [r["boot"] for r in _restarts(m)] == ["one", "two"]


def test_one_boot_is_one_row_however_many_repos_start_at_once(m):
    """8 leads started within a second of each other on 2026-12-24 and left 8 rows."""
    repos = sorted(f"/r{i}" for i in range(8))
    for r in repos:
        _row(m, BOOT - 3600, repo=r)
    ready = threading.Barrier(len(repos))

    def start(repo):
        ready.wait()
        boots.log_restart(repo)
    threads = [threading.Thread(target=start, args=(r,)) for r in repos]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    (row,) = _restarts(m)
    assert row["repos"] == repos and len(m.log()) == 9
    before = cli.LOG.read_bytes()
    boots.log_restart("/r3")
    assert cli.LOG.read_bytes() == before


def test_a_later_boot_is_a_new_row_and_old_rows_still_count(m):
    _row(m, BOOT - 3600)
    _row(m, BOOT, event="restart", route="pane")  # written before rows had `repos`
    boots.log_restart(str(m.root))
    assert len(_restarts(m)) == 1
    (loadguard.PROC / "stat").write_text(f"btime {BOOT + 7200}\n")
    boots.log_restart(str(m.root))
    assert [r.get("repos") for r in _restarts(m)] == [None, [str(m.root)]]


def test_no_row_for_a_repo_with_no_history_or_an_unreadable_boot_time(m):
    boots.log_restart(str(m.root))
    assert not cli.LOG.exists()
    _row(m, BOOT - 3600)
    (loadguard.PROC / "stat").unlink()
    boots.log_restart(str(m.root))
    assert _restarts(m) == []


def test_a_log_that_cannot_be_written_never_stops_a_start(m, monkeypatch):
    _row(m, BOOT - 3600)

    def full(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(logrec, "amend", full)
    boots.log_restart(str(m.root))


def test_it_starts_no_process(m, monkeypatch):
    """It runs at every mates start: one file read, so nothing can pile up or slow Windows."""
    import subprocess

    def no(*a, **k):
        raise AssertionError("started a process")
    _row(m, BOOT - 3600)
    monkeypatch.setattr(subprocess, "Popen", no)
    boots.log_restart(str(m.root))
    assert len(_restarts(m)) == 1
