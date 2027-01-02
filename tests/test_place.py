"""Qwen's place in a conversation, saved before an unload and put back after the next load
(mates/place.py). One fake server plays both Ollama and its llama-server; no model is loaded."""
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import cli  # noqa: F401  (before place: the modules import each other)
import loadguard
import place

MODEL = "qwen-x:latest"


class Fake:
    """`calls`: every POST, in order, as (path, body). `loaded`: the model /api/ps lists."""

    def __init__(self):
        self.calls, self.loaded, self.digest = [], None, "d1"
        self.saved, self.fail, self.load_s = 34146, (), 0
        fake = self

        class H(http.server.BaseHTTPRequestHandler):
            def say(self, d, code=200):
                body = json.dumps(d).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                name = fake.loaded
                self.say({"models": [{"name": name, "model": name, "digest": fake.digest}] if name
                          else []} if self.path == "/api/ps" else {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.calls.append((self.path, body))
                if any(f in self.path for f in fake.fail):
                    return self.say({"error": {"code": 400, "message": "no"}}, 400)
                if self.path == "/api/generate":
                    time.sleep(fake.load_s)
                    fake.loaded = body["model"]
                    return self.say({"done": True})
                f = place.FOLDER / body["filename"]
                if self.path == "/slots/0?action=save":
                    f.write_bytes(b"x" * 10)
                    return self.say({"n_saved": fake.saved, "n_written": 10})
                assert self.path == "/slots/0?action=restore" and f.exists()
                return self.say({"n_restored": fake.saved})

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.host = f"127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def paths(self):
        return [p for p, _ in self.calls]


@pytest.fixture
def q(tmp_path, monkeypatch):
    f = Fake()
    monkeypatch.setattr(place, "FOLDER", tmp_path / "slot-saves")
    place.FOLDER.mkdir()
    monkeypatch.setattr(place, "runner", lambda host, *a: f.host if f.loaded else None)
    yield f
    f.srv.shutdown()
    f.srv.server_close()


def _files():
    return sorted(p.name for p in place.FOLDER.iterdir() if p.suffix in (".bin", ".json"))


def _saved(q):
    """A place saved, then the model unloaded."""
    q.loaded = MODEL
    assert place.save(q.host)
    q.loaded = None
    q.calls.clear()


def test_a_save_keeps_the_place_and_notes_whose_it_is(q):
    q.loaded = MODEL
    assert "34146" in place.save(q.host)
    assert q.calls == [("/slots/0?action=save", {"filename": "place.bin"})]
    note = json.loads((place.FOLDER / "place.json").read_text())
    assert (note["model"], note["digest"], note["tokens"]) == (MODEL, "d1", 34146)
    assert abs(note["at"] - time.time()) < 5 and _files() == ["place.bin", "place.json"]
    assert (place.FOLDER / "place.json").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("why", ["no folder", "no model", "no runner", "refused", "nothing in it"])
def test_a_save_that_cannot_be_leaves_no_place_behind(q, monkeypatch, why):
    q.loaded = MODEL
    if why == "no folder":
        place.FOLDER.rmdir()
    else:  # a place from an earlier time: not the newest one any more
        assert place.save(q.host)
    if why == "no model":
        q.loaded = None
    if why == "no runner":
        monkeypatch.setattr(place, "runner", lambda host, *a: None)
    if why == "refused":
        q.fail = ("save",)
    if why == "nothing in it":
        q.saved = 0
    q.calls.clear()
    assert place.save(q.host) is None
    if why == "no folder":
        assert not place.FOLDER.exists() and q.calls == []
    elif why == "no model":
        assert _files() == ["place.bin", "place.json"]  # it is still waiting for the next load
    else:
        assert _files() == []


def test_a_server_that_is_gone_is_no_error(q):
    _saved(q)
    q.srv.shutdown()
    q.srv.server_close()
    assert place.save(q.host) is None and place.restore(q.host, MODEL) is None


def test_a_restore_loads_the_model_first_and_uses_the_place_up(q):
    _saved(q)
    assert "34146" in place.restore(q.host, MODEL)
    assert q.calls == [("/api/generate", {"model": MODEL}),
                       ("/slots/0?action=restore", {"filename": "place.bin"})]
    assert _files() == []
    q.loaded = None
    assert place.restore(q.host, MODEL) is None and len(q.calls) == 2


def test_a_slow_load_is_not_given_up(q, monkeypatch):
    """One took over 150 s from the disk: given up at 150 s, it began again from the start."""
    _saved(q)
    limits, http = {}, place._http

    def note(url, body=None, timeout=10):
        limits[url.rsplit("/", 1)[1]] = timeout
        return http(url, body, timeout)
    monkeypatch.setattr(place, "_http", note)
    assert place.restore(q.host, MODEL)
    relay = (Path(place.__file__).parent.parent / "bin" / "qwen-relay").read_text()
    cut = int(re.search(r'"restore", to, str\(model\)\], timeout=(\d+)', relay)[1])
    assert 600 <= limits["generate"] < cut


def test_nothing_is_loaded_without_a_place_that_fits(q):
    assert place.restore(q.host, MODEL) is None and q.calls == []
    _saved(q)
    assert place.restore(q.host, "another:latest") is None and q.calls == []
    q.loaded = MODEL  # loaded already, by a request that came first: its place is newer
    assert place.restore(q.host, MODEL) is None and q.calls == []
    assert _files() == []


def test_an_old_place_is_thrown_away(q):
    _saved(q)
    f = place.FOLDER / "place.json"
    note = json.loads(f.read_text())
    f.write_text(json.dumps({**note, "at": time.time() - place.KEEP_S - 1}))
    assert place.restore(q.host, MODEL) is None and q.calls == [] and _files() == []


def test_a_broken_note_is_thrown_away(q):
    _saved(q)
    (place.FOLDER / "place.json").write_text("{")
    assert place.restore(q.host, MODEL) is None and q.calls == [] and _files() == []


def test_a_model_that_changed_under_its_name_gets_no_old_place(q):
    _saved(q)
    q.digest = "d2"
    assert place.restore(q.host, MODEL) is None
    assert q.paths() == ["/api/generate"] and _files() == []


@pytest.mark.parametrize("what", ["generate", "restore"])
def test_a_restore_that_fails_is_not_tried_again(q, what):
    _saved(q)
    q.fail = (what,)
    assert place.restore(q.host, MODEL) is None and _files() == []


def test_two_requests_at_once_load_it_once_and_both_wait_for_it(q):
    _saved(q)
    q.load_s = 0.5
    ends = []

    def go():
        place.restore(q.host, MODEL)
        ends.append(len(q.calls))
    ts = [threading.Thread(target=go) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert q.paths() == ["/api/generate", "/slots/0?action=restore"] and ends == [2, 2]


def test_a_restore_waits_for_a_save_that_is_not_done(q, monkeypatch):
    q.loaded = MODEL
    did, http = [], place._http

    def slow(url, *a, **k):
        if "save" in url:
            t.start()
            time.sleep(0.3)
            did.append("saved")
        return http(url, *a, **k)
    monkeypatch.setattr(place, "_http", slow)
    t = threading.Thread(target=lambda: (place.restore(q.host, MODEL), did.append("looked")))
    assert place.save(q.host)
    t.join(5)
    assert did == ["saved", "looked"]


def test_the_two_commands(q, monkeypatch, capsys):
    monkeypatch.setattr(place, "save", lambda *a: f"saved {a}")
    monkeypatch.setattr(place, "restore", lambda *a: f"restored {a}")
    assert [place.main(a) for a in (["save", "h"], ["restore", "h", "m"], ["save"])] == [0] * 3
    out, err = capsys.readouterr()
    assert out == "" and err == "qwen: saved ('h',)\nqwen: restored ('h', 'm')\n"


def _proc(root, pid, ppid, argv, env=(), name="x (y) z"):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    (d / "environ").write_bytes(b"\0".join(e.encode() for e in env) + b"\0")
    (d / "stat").write_text(f"{pid} ({name}) S {ppid} 1 1 0")


def test_the_runner_is_the_llama_server_under_that_ollama(tmp_path):
    p, serve = tmp_path / "proc", ["/usr/local/bin/ollama", "serve"]
    _proc(p, 10, 1, serve, ["A=b", "OLLAMA_HOST=127.0.0.1:1111"])
    _proc(p, 20, 1, serve, ["OLLAMA_HOST=http://127.0.0.1:2222"])
    _proc(p, 11, 10, ["/x/llama-server", "--model", "m", "--port", "41000", "--slots"])
    _proc(p, 21, 20, ["/x/llama-server", "--port", "42000"])
    _proc(p, 30, 10, ["/x/other", "--port", "43000"])
    (p / "self").mkdir()
    assert place.runner("127.0.0.1:1111", p) == "127.0.0.1:41000"
    assert place.runner("127.0.0.1:2222", p) == "127.0.0.1:42000"
    assert place.runner("127.0.0.1:3333", p) is None
    assert place.runner("127.0.0.1:1111", p, uid=os.getuid() + 1) is None


def test_the_command_never_fails_a_request(tmp_path):
    """The model relay runs it before a chat request, isolated (-I) and from any folder."""
    prog = Path(place.__file__).resolve()
    for args in (["restore", "127.0.0.1:9", MODEL], ["save", "127.0.0.1:9"], ["restore"], []):
        r = subprocess.run([sys.executable, "-I", str(prog), *args], cwd=tmp_path, timeout=20,
                           env={**os.environ, "XDG_STATE_HOME": str(tmp_path)},
                           capture_output=True, text=True)
        assert r.returncode == 0 and "Traceback" not in r.stderr and r.stdout == ""


def test_tests_leave_the_real_place_alone():
    """Tests of an unload threw away the place that the real Qwen had saved (2027-01-01)."""
    assert place.FOLDER != loadguard.QWEN_STATE / "slot-saves"
