"""One log row per machine restart and repo, written when mates next starts there (offer of
2026-12-16: a blue screen looked like 9.5 h of unlogged work)."""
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


def test_each_repo_gets_its_own_row(m):
    _row(m, BOOT - 3600)
    _row(m, BOOT - 3600, repo="/other")
    boots.log_restart(str(m.root))
    boots.log_restart("/other")
    assert sorted(r["repo"] for r in _restarts(m)) == sorted([str(m.root), "/other"])


def test_no_row_for_a_repo_with_no_history_or_an_unreadable_boot_time(m):
    boots.log_restart(str(m.root))
    assert not cli.LOG.exists()
    _row(m, BOOT - 3600)
    (loadguard.PROC / "stat").unlink()
    boots.log_restart(str(m.root))
    assert _restarts(m) == []


def test_a_log_that_cannot_be_written_never_stops_a_start(m, monkeypatch):
    _row(m, BOOT - 3600)

    def full(*a):
        raise OSError("disk full")
    monkeypatch.setattr(logrec, "write", full)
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
