"""The 5070 Ti fits Charlie or Qwen: a Qwen chat request takes it from Charlie.

bin/qwen-gpu-take drops Charlie only when Charlie is loaded: the running hosaka-server is asked to
drop it in place, and is restarted only when it cannot be asked. The charlie flag goes off either
way. `qwen-gpu-take back` (from `qwen stop`) has it load Charlie again, with the same fallback.
qwen-relay out --take runs it before each chat request and never before other calls."""
import contextlib
import http.server
import json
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


class _Hosaka(http.server.BaseHTTPRequestHandler):
    """The voice server's switch: GET /charlie, POST /charlie/on and /off, for the right token."""

    def _answer(self):
        self.server.calls.append(f"{self.command} {self.path}")
        ok = self.headers.get("Authorization") == "Bearer s3cret"
        if self.command == "POST" and ok and not self.server.stuck:
            self.server.charlie = self.path.rsplit("/", 1)[1]
        body = json.dumps({"charlie": self.server.charlie} if ok else {"detail": "no"}).encode()
        self.send_response(200 if ok and not (self.server.stuck and self.command == "POST")
                           else 500 if ok else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer  # the names http.server calls

    def log_message(self, *a):
        pass


@pytest.fixture
def hosaka(tmp_path):
    """A running voice server and an env in which qwen-gpu-take finds it and its token."""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Hosaka)
    srv.calls, srv.charlie, srv.stuck = [], "on", False
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    conf = tmp_path / ".config" / "hosaka"
    conf.mkdir(parents=True)
    srv.token = conf / "gpu-mode.env"
    srv.token.write_text("OTHER=1\nGPU_MODE_TOKEN=s3cret\n")
    srv.take = lambda *args, **kw: subprocess.run(
        [str(TAKE), *args], capture_output=True, text=True, check=True,
        env={**_env(tmp_path, **kw), "HOSAKA_URL": f"http://127.0.0.1:{srv.server_address[1]}"})
    srv.flag = lambda: (tmp_path / "hosaka" / "charlie").read_text().strip()
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize("state", ["on", "loading"])
def test_a_loaded_charlie_is_dropped_in_the_running_server(hosaka, tmp_path, state):
    _flag(tmp_path, "off")  # loaded in place since: only the server knows
    hosaka.charlie = state
    r = hosaka.take()
    assert hosaka.calls[-1] == "POST /charlie/off" and hosaka.charlie == "off"
    assert not _restarted(tmp_path) and "dropped Charlie" in r.stderr and "s3cret" not in r.stderr
    hosaka.calls.clear()
    hosaka.take()  # the next chat request finds it gone
    assert hosaka.calls == ["GET /charlie"]


def test_the_flag_goes_off_so_a_later_restart_stays_without_charlie(hosaka, tmp_path):
    _flag(tmp_path, "on")
    hosaka.take()
    assert hosaka.flag() == "off"


def test_a_dropped_charlie_is_left_alone_whatever_the_flag_says(hosaka, tmp_path):
    _flag(tmp_path, "on")
    hosaka.charlie = "off"
    hosaka.take()
    assert hosaka.calls == ["GET /charlie"] and not _restarted(tmp_path)


def test_every_request_renews_the_hold_on_charlies_return(hosaka, tmp_path):
    _flag(tmp_path, "off")
    flag = tmp_path / "hosaka" / "charlie"
    os.utime(flag, (1, 1))
    hosaka.charlie = "off"
    hosaka.take()
    assert hosaka.flag() == "off" and flag.stat().st_mtime > 1
    flag.unlink()  # a machine without hosaka gets no flag file
    hosaka.take()
    assert not flag.exists()


def test_a_server_that_cannot_drop_it_is_restarted(hosaka, tmp_path):
    _flag(tmp_path, "on")
    hosaka.stuck = True
    r = hosaka.take()
    assert _restarted(tmp_path) and hosaka.flag() == "off" and "restarted" in r.stderr


def test_without_the_right_token_the_flag_decides_and_a_restart_drops_it(hosaka, tmp_path):
    _flag(tmp_path, "on")
    hosaka.token.write_text("GPU_MODE_TOKEN=old\n")
    hosaka.take()
    assert _restarted(tmp_path) and hosaka.charlie == "on"


def test_back_loads_charlie_in_the_running_server(hosaka, tmp_path):
    _flag(tmp_path, "off")
    hosaka.charlie = "off"
    r = hosaka.take("back")
    assert hosaka.calls == ["POST /charlie/on"] and hosaka.charlie == "on"
    assert hosaka.flag() == "on" and not _restarted(tmp_path) and "kept running" in r.stdout


def test_back_restarts_a_server_that_cannot_load_it(hosaka, tmp_path):
    _flag(tmp_path, "off")
    hosaka.charlie, hosaka.stuck = "off", True
    r = hosaka.take("back")
    assert _restarted(tmp_path) and hosaka.flag() == "on" and "restarted" in r.stdout


@pytest.mark.parametrize("glados,restarts", [("0", True), ("1", False)])
def test_back_restarts_a_server_that_came_up_without_glados(hosaka, tmp_path, glados, restarts):
    hosaka.charlie = "off"
    srv = subprocess.Popen(["sleep", "30"], env={"HOSAKA_GLADOS": glados})
    try:
        hosaka.take("back", pid=str(srv.pid))
    finally:
        srv.kill()
        srv.wait()
    assert _restarted(tmp_path) == restarts and (hosaka.calls == []) == restarts


def test_an_answer_that_names_no_state_is_no_answer(hosaka, tmp_path):
    _flag(tmp_path, "on")
    hosaka.token.write_text("GPU_MODE_TOKEN=s3cret\n")
    stub = tmp_path / "stub"
    stub.mkdir(exist_ok=True)
    (stub / "curl").write_text("#!/bin/sh\nexit 0\n")
    (stub / "curl").chmod(0o755)
    hosaka.take()
    assert _restarted(tmp_path) and hosaka.calls == []


def test_the_token_never_shows_in_a_process_list(hosaka, tmp_path):
    seen = tmp_path / "argv"
    stub = tmp_path / "stub"
    stub.mkdir(exist_ok=True)
    (stub / "curl").write_text(f'#!/bin/sh\necho "$*" >> {seen}\nexec /usr/bin/curl "$@"\n')
    (stub / "curl").chmod(0o755)
    hosaka.take()
    assert "charlie/off" in seen.read_text() and "s3cret" not in seen.read_text()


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
