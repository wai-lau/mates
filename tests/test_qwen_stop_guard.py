"""bin/qwen-server.sh stop_server: never stop the server under a live qwen session."""
import pathlib
import subprocess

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
