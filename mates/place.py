"""The model's place in a conversation: saved before an unload, put back after the next load.

A loaded model carries its conversation in the server's slots; reading 34,000 tokens again
takes 55 s, putting them back from a saved place takes 0.2 s (measured). `save` asks the
llama-server under Ollama to write the slots to FOLDER before the model is unloaded; `restore`
loads the model and puts them back after the next load. Best effort: neither raises.
"""
import contextlib
import fcntl
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I leaves the folder off the path

import loadguard

FOLDER = loadguard.QWEN_STATE / "slot-saves"  # never created: without it nothing is saved
KEEP_S = 172800  # two days: an older place is thrown away
# A load took 17 s from the file cache and over 150 s from the disk (2026-12-31). Giving up
# throws the load away, and the request that needs the model starts it all over.
LOAD_S = 900
BIN = "place.bin"
NOTE = "place.json"


def _http(url, body=None, timeout=10):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data)  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return json.loads(r.read() or b"{}")


def _loaded(host):
    """(name, digest) of the first model /api/ps lists, or None when none is loaded."""
    for m in _http(f"http://{host}/api/ps").get("models") or []:
        return m.get("name") or m.get("model"), m.get("digest")
    return None


def _throw_away():
    for name in (BIN, NOTE):
        with contextlib.suppress(OSError):
            (FOLDER / name).unlink()


def runner(host, proc=None, uid=None):
    """"127.0.0.1:PORT" of the llama-server whose parent is this user's `ollama serve` with that
    OLLAMA_HOST, or None. Read from /proc the way loadguard.ollama_hosts does."""
    proc = loadguard.PROC if proc is None else proc
    uid = os.getuid() if uid is None else uid
    try:
        pids = {p.name: p for p in proc.iterdir() if p.name.isdigit()}
    except OSError:
        return None
    serve = None
    for pid, p in pids.items():
        try:
            if p.stat().st_uid != uid:
                continue
            argv = (p / "cmdline").read_bytes().split(b"\0")
            if Path(argv[0].decode(errors="replace")).name != "ollama" or b"serve" not in argv[1:]:
                continue
            env = (p / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        for kv in env:
            if kv.startswith(b"OLLAMA_HOST="):
                h = kv[len(b"OLLAMA_HOST="):].decode(errors="replace").removeprefix("http://")
                if h == host:
                    serve = pid
        if serve is not None:
            break
    if serve is None:
        return None
    for _, p in pids.items():
        try:
            if p.stat().st_uid != uid:
                continue
            argv = (p / "cmdline").read_bytes().split(b"\0")
            if Path(argv[0].decode(errors="replace")).name != "llama-server":
                continue
            stat = (p / "stat").read_text().rsplit(") ", 1)[1].split()
            if stat[1] != serve:  # the ppid field of stat (rsplit: a comm may hold ") ")
                continue
            i = argv.index(b"--port")
            return f"127.0.0.1:{argv[i + 1].decode(errors='replace')}"
        except (OSError, ValueError, IndexError):
            continue
    return None


def save(host):
    """Save the loaded model's place: a line for people naming the tokens, or None. With no
    model loaded an earlier place is left alone; a failed save leaves no place behind."""
    if not FOLDER.is_dir():
        return None
    with contextlib.suppress(OSError), _lock():
        return _save(host)


@contextlib.contextmanager
def _lock():
    """One save or restore at a time: a restore clears away a place that has no note yet."""
    with open(FOLDER / "place.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _save(host):
    try:
        loaded = _loaded(host)
        if loaded is None:
            return None
        model, digest = loaded
        tokens = 0
        where = runner(host)
        if where:
            tokens = _http(f"http://{where}/slots/0?action=save", {"filename": BIN},
                           timeout=30).get("n_saved", 0)
        if not tokens:  # no runner, an error, or 0 tokens: no place stays behind
            _throw_away()
            return None
        note = {"model": model, "digest": digest, "tokens": tokens, "at": time.time()}
        (FOLDER / NOTE).write_text(json.dumps(note))
        os.chmod(FOLDER / NOTE, 0o600)
        return f"place saved: {tokens} tokens of {model}, ready for the next load"
    except Exception:
        _throw_away()
        return None


def restore(host, model):
    """Put a waiting place of `model` back after the model loads: a line naming the tokens, or
    None. Acts only when no model is loaded; the place is used up, also when that fails.
    Two callers at once: the second waits on a lock file, then finds nothing to do."""
    if not FOLDER.is_dir():
        return None
    with contextlib.suppress(OSError), _lock():
        return _restore(host, model)


def _restore(host, model):
    try:
        note = json.loads((FOLDER / NOTE).read_text())
    except (OSError, ValueError):
        _throw_away()  # a broken note leaves its bin behind only to mislead: both go
        return None
    try:
        if note.get("model") != model:
            return None  # another model's place stays
        if time.time() - note.get("at", 0) > KEEP_S:
            _throw_away()
            return None
        if _loaded(host) is not None:  # a request that came first loaded it: its place is newer
            _throw_away()
            return None
        _http(f"http://{host}/api/generate", {"model": model}, timeout=LOAD_S)
        ps = _loaded(host)
        if ps is None or ps[1] != note.get("digest"):
            _throw_away()  # a model that changed under its name gets no old place
            return None
        tokens = 0
        where = runner(host)
        if where:
            tokens = _http(f"http://{where}/slots/0?action=restore", {"filename": BIN},
                           timeout=30).get("n_restored", 0)
        _throw_away()  # the place is used up, also when the restore fails
        if not tokens:
            return None
        return f"place restored: {tokens} tokens of {model}"
    except Exception:
        _throw_away()
        return None


def main(argv):
    """`restore HOST MODEL` for the model relay and `qwen warm`, `save HOST` for `qwen stop`."""
    line = None
    if len(argv) == 3 and argv[0] == "restore":
        line = restore(argv[1], argv[2])
    elif len(argv) == 2 and argv[0] == "save":
        line = save(argv[1])
    if line:
        print(f"qwen: {line}", file=sys.stderr)
    return 0  # wrong arguments are no failure for the relay that runs this


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
