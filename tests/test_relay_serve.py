"""qwen-relay for `qwen serve`: `expose` puts OpenCode's port inside the sandbox on a unix
socket, `in` puts that socket on a host port, and `in` never connects through a symlink
(Qwen can write the folder the socket lives in)."""
import os
import pathlib
import socket
import socketserver
import subprocess
import sys
import threading
import time

import pytest

RELAY = pathlib.Path(__file__).resolve().parent.parent / "bin" / "qwen-relay"


class _Echo(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.sendall(b"echo:" + self.request.recv(1024))


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _start(*args, wait_sock=None, wait_port=None):
    p = subprocess.Popen([sys.executable, "-I", str(RELAY), *args], stderr=subprocess.DEVNULL)
    for _ in range(100):
        if wait_sock and wait_sock.exists():
            break
        if wait_port and socket.socket().connect_ex(("127.0.0.1", wait_port)) == 0:
            break
        time.sleep(0.05)
    return p


def _ask(port):
    """What comes back for b"hi": b"" when the relay drops the connection. No half-close
    (the relays close both ways at the first EOF, as HTTP clients never half-close)."""
    with socket.create_connection(("127.0.0.1", port), timeout=3) as c:
        data = b""
        try:
            c.sendall(b"hi")
            while len(data) < 7 and (chunk := c.recv(1024)):
                data += chunk
        except (ConnectionResetError, BrokenPipeError):
            pass
        return data


@pytest.fixture
def procs():
    ps = []
    yield ps
    for p in ps:
        p.kill()
        p.wait()


def test_expose_then_in_reaches_the_inner_port(private_dir, procs):
    up = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Echo)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    sock, port = private_dir / "oc.sock", _free_port()
    procs.append(_start("expose", "--sock", str(sock), "--to", f"127.0.0.1:{up.server_address[1]}",
                        wait_sock=sock))
    assert oct(os.stat(sock).st_mode & 0o777) == "0o600"
    procs.append(_start("in", "--sock", str(sock), "--listen", f"127.0.0.1:{port}", wait_port=port))
    assert _ask(port) == b"echo:hi"
    up.shutdown()


def test_in_never_connects_through_a_symlink(private_dir, procs):
    real = private_dir / "real.sock"
    up = socketserver.ThreadingUnixStreamServer(str(real), _Echo)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    link, port = private_dir / "oc.sock", _free_port()
    link.symlink_to(real)
    procs.append(_start("in", "--sock", str(link), "--listen", f"127.0.0.1:{port}", wait_port=port))
    assert _ask(port) == b""
    link.unlink()
    link.symlink_to(real)  # the same target by a fresh link: still refused
    assert _ask(port) == b""
    up.shutdown()


def test_in_still_reaches_a_plain_socket(private_dir, procs):
    real = private_dir / "oc.sock"
    up = socketserver.ThreadingUnixStreamServer(str(real), _Echo)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    port = _free_port()
    procs.append(_start("in", "--sock", str(real), "--listen", f"127.0.0.1:{port}", wait_port=port))
    assert _ask(port) == b"echo:hi"
    up.shutdown()
