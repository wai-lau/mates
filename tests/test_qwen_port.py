"""bin/qwen's server port: a restarted server takes the previous port when it is free, so an open
Qwen pane's model relay (its --to address is fixed at pane start) keeps working; else any free port."""
import socket
import subprocess
from pathlib import Path

QWEN = Path(__file__).resolve().parent.parent / "bin" / "qwen"


def free_port(state):
    fn = next(line for line in QWEN.read_text().splitlines() if line.startswith("free_port()"))
    r = subprocess.run(["bash", "-c", f"STATE={state}\n{fn}\nfree_port"], capture_output=True, text=True, check=True)
    return int(r.stdout.strip())


def test_a_restarted_server_gets_the_same_port_unless_it_is_taken(tmp_path):
    first = free_port(tmp_path)
    assert (tmp_path / "server.port").read_text().strip() == str(first)
    assert free_port(tmp_path) == first
    busy = socket.socket()
    busy.bind(("127.0.0.1", first))
    busy.listen()
    try:
        other = free_port(tmp_path)
    finally:
        busy.close()
    assert other != first and (tmp_path / "server.port").read_text().strip() == str(other)
