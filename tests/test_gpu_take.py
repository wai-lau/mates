"""The 5070 Ti fits Charlie or Qwen: a Qwen chat request takes it from Charlie.

bin/qwen-gpu-take drops Charlie (flag off, hosaka-server restarted) only when Charlie is
loaded; qwen-relay out --take runs it before each chat request and never before other calls."""
import contextlib
import os
import pathlib
import socket
import socketserver
import subprocess
import sys
import threading
import time

import pytest

BIN = pathlib.Path(__file__).resolve().parent.parent / "bin"
TAKE = BIN / "qwen-gpu-take"


def _env(tmp_path, *, active=True, pid="0"):
    stub = tmp_path / "stub"
    stub.mkdir(exist_ok=True)
    log = tmp_path / "systemctl.log"
    (stub / "systemctl").write_text(
        "#!/bin/sh\n"
        f"echo \"$*\" >> '{log}'\n"
        f"case \"$*\" in *is-active*) echo {'active' if active else 'inactive'} ;;"
        f" *show*) echo {pid} ;; esac\n")
    (stub / "systemctl").chmod(0o755)
    return {"PATH": f"{stub}:/usr/bin:/bin", "HOME": str(tmp_path), "XDG_STATE_HOME": str(tmp_path)}


def _flag(tmp_path, value):
    (tmp_path / "hosaka").mkdir(exist_ok=True)
    (tmp_path / "hosaka" / "charlie").write_text(value + "\n")


def _restarted(tmp_path):
    log = tmp_path / "systemctl.log"
    return log.exists() and "--user restart hosaka-server" in log.read_text()


def test_charlie_loaded_is_dropped(tmp_path):
    _flag(tmp_path, "on")
    r = subprocess.run([str(TAKE)], env=_env(tmp_path), capture_output=True, text=True)
    assert r.returncode == 0
    assert _restarted(tmp_path)
    assert (tmp_path / "hosaka" / "charlie").read_text().strip() == "off"


def test_nicole_only_hosaka_is_left_alone(tmp_path):
    _flag(tmp_path, "off")
    subprocess.run([str(TAKE)], env=_env(tmp_path), check=True)
    assert not _restarted(tmp_path)


def test_hosaka_down_is_left_alone(tmp_path):
    _flag(tmp_path, "on")
    subprocess.run([str(TAKE)], env=_env(tmp_path, active=False), check=True)
    assert not _restarted(tmp_path)


@pytest.mark.parametrize("charlie_env,restarts", [("0", False), ("1", True)])
def test_the_running_servers_own_env_wins_over_the_flag(tmp_path, charlie_env, restarts):
    _flag(tmp_path, "on" if charlie_env == "0" else "off")
    srv = subprocess.Popen(["sleep", "30"], env={"HOSAKA_CHARLIE": charlie_env})
    try:
        subprocess.run([str(TAKE)], env=_env(tmp_path, pid=str(srv.pid)), check=True)
    finally:
        srv.kill()
        srv.wait()
    assert _restarted(tmp_path) is restarts


class _Ok(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        with contextlib.suppress(OSError):
            self.request.recv(65536)
        self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")


@pytest.fixture
def take_relay(private_dir):
    up = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Ok)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    marks = private_dir / "took"
    prog = private_dir / "take.sh"
    prog.write_text(f"#!/bin/sh\necho x >> '{marks}'\n")
    prog.chmod(0o755)
    sock = private_dir / "model.sock"
    p = subprocess.Popen([sys.executable, "-I", str(BIN / "qwen-relay"), "out", "--sock", str(sock),
                          "--to", f"127.0.0.1:{up.server_address[1]}", "--take", str(prog)],
                         stderr=subprocess.DEVNULL)
    for _ in range(100):
        if sock.exists():
            break
        time.sleep(0.05)
    yield sock, marks
    p.kill()
    p.wait()
    up.shutdown()


def _send(sock, raw):
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(5)
        c.connect(str(sock))
        c.sendall(raw)
        data = b""
        while chunk := c.recv(65536):
            data += chunk
        return data


def _takes(marks):
    return len(marks.read_text().splitlines()) if marks.exists() else 0


def test_relay_takes_the_gpu_before_each_chat_request_only(take_relay):
    sock, marks = take_relay
    body = b'{"model":"m","messages":[]}'
    chat = (b"POST /v1/chat/completions HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
            b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
    assert b"200 OK" in _send(sock, b"GET /api/version HTTP/1.1\r\nHost: x\r\n\r\n")
    assert _takes(marks) == 0
    assert b"200 OK" in _send(sock, chat)
    assert b"200 OK" in _send(sock, chat)
    assert _takes(marks) == 2
    assert os.access(marks, os.R_OK)
