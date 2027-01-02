import os
import sys
import pathlib
import subprocess
import time
import uuid
import pytest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "mates"))
REAL_HOME = pathlib.Path.home()  # before any test points HOME at a temp folder


def tmux_socket(name):
    return pathlib.Path(os.environ.get("TMUX_TMPDIR") or "/tmp") / f"tmux-{os.getuid()}" / name


def _listening(name):
    return subprocess.run(["tmux", "-L", name, "list-sessions"], capture_output=True).returncode == 0


@pytest.fixture
def private_tmux():
    """A name for a private `tmux -L` server. Teardown kills it and removes its socket
    (kill-server leaves the socket file behind), and fails the test if it remains."""
    name = f"mates-test-{uuid.uuid4().hex[:8]}"
    yield name
    subprocess.run(["tmux", "-L", name, "kill-server"], capture_output=True)
    for _ in range(50):
        if not _listening(name):
            break
        time.sleep(0.05)
    sock = tmux_socket(name)
    if sock.exists() and not _listening(name):
        sock.unlink()
    assert not sock.exists(), f"tmux socket left behind: {sock}"


# Tests that need the host's own layout (the real home folder, Wai's state folders, a runtime build
# that sees them) and so fail inside `mates check`'s sandbox, where HOME is /home/qwen. Skipped
# there, so a Qwen check can run the whole suite; the lead's full run outside still runs them.
HOST_ONLY = {
    "test_runtime_builds_and_restarts_idle_panes", "test_runtime_unchanged_restarts_nothing",
    "test_runtime_failure_keeps_the_old_runtime", "test_runtime_is_logged",
    "test_runtime_restarts_a_pane_left_on_an_old_runtime",
    "test_runtime_skips_a_pane_that_got_busy_during_the_build",
    "test_runtime_skips_a_pane_wai_typed_in_during_the_build", "test_launch_uses_a_built_runtime",
    "test_runtime_shows_what_it_builds", "test_runtime_keeps_what_other_commands_wrote_meanwhile",
    "test_runtime_default_root_is_private_state", "test_build_sees_no_home_and_no_lead_checkout",
    "test_web_still_refuses_local_targets",  # the sandbox has no /etc/hosts entry for localhost
}
IN_QWEN_SANDBOX = pathlib.Path("/home/qwen") == REAL_HOME


def pytest_collection_modifyitems(config, items):
    if not IN_QWEN_SANDBOX:
        return
    skip = pytest.mark.skip(reason="needs the host layout; runs in the lead's full suite, not in a Qwen check")
    for item in items:
        if item.originalname in HOST_ONLY:
            item.add_marker(skip)


@pytest.fixture
def private_dir():
    """A fresh mode-700 folder that passes fsutil.safe_ancestry (under the user runtime
    folder: tmp_path sits under /tmp, which others can write). Removed after."""
    import shutil
    import tempfile
    import fsutil
    try:
        base = fsutil._private_base()
    except fsutil.UnsafeDir:
        # `mates check`'s sandbox starts with an empty environment and no /run/user, so every
        # test that used this errored with UnsafeDir and no Qwen task on this repo could pass its
        # check (2026-11-23). There, a mode-700 folder in the home folder stands in.
        base = REAL_HOME / ".mates-test-runtime"
        base.mkdir(mode=0o700, exist_ok=True)
        os.chmod(base, 0o700)
        os.environ["XDG_RUNTIME_DIR"] = str(base)  # for the code under test, which asks again
    d = pathlib.Path(tempfile.mkdtemp(prefix="mates-test-", dir=base))
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch, request):
    """No test reaches real state (structure review 2026-11-17): cli.LOG and session.STATE_DIR
    are fixed when the modules load, so a test that logs without its own harness wrote Wai's
    real audit log; launch tests started a detached reaper against her real tmux server; and
    the 5 s pane stagger slowed every launch test. Opt back in to the reaper with the
    `real_reaper` marker."""
    import cli
    import session
    monkeypatch.setattr(cli, "LOG", tmp_path / "audit-log.jsonl")
    monkeypatch.setattr(session, "STATE_DIR", tmp_path / "state-sessions")
    import usage
    monkeypatch.setattr(usage, "snooze_path", lambda: tmp_path / "no-pace-snooze")  # Wai's real snooze
    monkeypatch.setattr(usage, "cache_path", lambda: tmp_path / "no-usage-cache")  # her real usage (turbo mode)
    monkeypatch.setenv("MATES_NO_NOTIFY", "1")  # never ping Wai's phone from a test
    import loadguard
    monkeypatch.setattr(loadguard, "NVIDIA_SMI", str(tmp_path / "no-nvidia-smi"))  # never unload her real model
    if "real_reaper" not in request.keywords:
        monkeypatch.setattr(cli, "start_reaper", lambda root: None)
    monkeypatch.setattr(cli, "PANE_STAGGER_S", 0)


def pytest_configure(config):
    config.addinivalue_line("markers", "e2e: end-to-end tests on a private tmux server with a fake OpenCode "
                                       "(tests/e2e; about 20 s; deselect with -m 'not e2e')")
    config.addinivalue_line("markers", "real_reaper: keep cli.start_reaper (the autouse fixture stubs it)")


@pytest.fixture(autouse=True)
def _quiet_machine(tmp_path, monkeypatch):
    """No test reads the host's CPU pressure, RAM or GPUs, or finds Wai's real Ollama: the load
    guard sees an idle machine (PSI, loadavg and meminfo are fake files, no nvidia-smi), no model
    server to unload and no saved place of Qwen's."""
    import loadguard
    import place
    psi = tmp_path / "psi-cpu"
    psi.write_text("some avg10=0.00 avg60=0.00 avg300=0.00 total=0\n")
    loadavg = tmp_path / "loadavg"
    loadavg.write_text("0.00 0.00 0.00 1/100 1\n")
    monkeypatch.setattr(loadguard, "PSI_CPU", psi)
    monkeypatch.setattr(loadguard, "LOADAVG", loadavg)
    empty_proc = tmp_path / "proc-empty"
    empty_proc.mkdir()
    monkeypatch.setattr(loadguard, "PROC", empty_proc)
    monkeypatch.setattr(loadguard, "POWERSHELL", str(tmp_path / "no-powershell"))  # Windows' memory
    monkeypatch.setattr(loadguard, "UNLOADED", tmp_path / "no-windows-unload.json")  # the real one
    monkeypatch.setattr(place, "FOLDER", tmp_path / "no-slot-saves")  # a failed save empties it
    # plenty of free RAM; no nvidia-smi reading (the GPU checks skip)
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 37748736 kB\nMemAvailable: 33554432 kB\n")
    monkeypatch.setattr(loadguard, "MEMINFO", meminfo)
    monkeypatch.setattr(loadguard, "NVIDIA_SMI", "/bin/false")
