"""bin/qwen-server.sh stop_server: never stop the server under a live qwen session."""
import pathlib
import subprocess
import threading
import time

import pytest

SERVER = pathlib.Path(__file__).resolve().parent.parent / "bin" / "qwen-server.sh"
# stop_server needs die and pgrep; a stub pgrep finds no server, so nothing real is touched.
PRELUDE = 'die() { echo "qwen: $*" >&2; exit 1; }; pgrep() { return 1; }; systemctl() { :; }; '


def stop(tmp_path, locks, anyway=False):
    state = tmp_path / "state"
    (state / "locks").mkdir(parents=True, exist_ok=True)
    for pid, what in locks.items():
        (state / "locks" / str(pid)).write_text(what + "\n")
    env = {"PATH": "/usr/bin:/bin", "STATE": str(state), "HOSAKA_STATE": str(tmp_path)}
    if anyway:
        env["QWEN_STOP_ANYWAY"] = "1"
    return subprocess.run(["bash", "-c", f'{PRELUDE} source "{SERVER}"; stop_server'],
                          env=env, capture_output=True, text=True)


def test_refuses_while_a_session_is_live(tmp_path):
    with subprocess.Popen(["sleep", "30"]) as live:
        try:
            r = stop(tmp_path, {live.pid: "opencode"})
        finally:
            live.kill()
    assert r.returncode == 1
    assert "not stopping" in r.stderr and str(live.pid) in r.stderr


def test_stops_when_only_dead_or_server_locks(tmp_path):
    with subprocess.Popen(["sleep", "30"]) as server:
        try:
            r = stop(tmp_path, {999999: "opencode", server.pid: "ollama-server"})
        finally:
            server.kill()
    assert r.returncode == 0, r.stderr


def test_override_stops_anyway(tmp_path):
    with subprocess.Popen(["sleep", "30"]) as live:
        try:
            r = stop(tmp_path, {live.pid: "opencode"}, anyway=True)
        finally:
            live.kill()
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("mode", ["homo", "emo"])
def test_charlie_comes_back_only_after_homo_and_once_the_server_has_exited(tmp_path, mode):
    (tmp_path / "gpu-mode").write_text(mode + "\n")
    (tmp_path / "state" / "locks").mkdir(parents=True)
    log, bin_ = tmp_path / "log", tmp_path / "bin"
    bin_.mkdir()
    slow = subprocess.Popen(  # a server that needs a moment to give the card back
        ["bash", "-c", "trap 'sleep 0.7; exit 0' TERM; while :; do sleep 0.05; done"],
        env={"PATH": "/usr/bin:/bin", "OLLAMA_HOST": "127.0.0.1:1"})
    threading.Thread(target=slow.wait, daemon=True).start()
    time.sleep(0.3)  # its trap is set
    (bin_ / "qwen-gpu-take").write_text(
        f"#!/bin/sh\nkill -0 {slow.pid} 2>/dev/null && s=up || s=gone\necho \"$1 $s\" >> {log}\n")
    (bin_ / "qwen-gpu-take").chmod(0o755)
    stubs = f'die() {{ exit 1; }}; pgrep() {{ echo {slow.pid}; }}; systemctl() {{ echo active; }}; '
    r = subprocess.run(["bash", "-uc", f'{stubs} source "{SERVER}"; stop_server'],
                       env={"PATH": "/usr/bin:/bin", "STATE": str(tmp_path / "state"),
                            "HOSAKA_STATE": str(tmp_path), "HERE": str(bin_)},
                       capture_output=True, text=True)
    assert r.returncode == 0 and "stopped server" in r.stdout, r.stderr
    assert (log.read_text() if log.exists() else "") == ("back gone\n" if mode == "homo" else "")
