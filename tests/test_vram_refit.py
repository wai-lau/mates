"""Unload Qwen's model when Windows has squeezed the display card since it loaded, so the next load
refits (on 2026-12-01 a squeezed card cut generation from 7 to 2.4 tokens/s)."""
import subprocess

import loadguard


def _smi(rows):
    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, stdout="".join(f"{t}, {f}\n" for t, f in rows), stderr="")
    return run


def _server(monkeypatch, loaded=True):
    calls = []

    def http(url, body=None):
        calls.append((url, body))
        return {"models": [{"name": "qwen"}]} if url.endswith("/api/ps") and loaded else {}
    monkeypatch.setattr(loadguard, "ollama_hosts", lambda *a, **k: ["127.0.0.1:1234"])
    return http, calls


def test_the_display_card_is_the_biggest():
    assert loadguard.display_free_mib(_smi([(6144, 1700), (16303, 450)])) == 450


def _tcp(tmp_path, *states):
    """A /proc/net/tcp with one connection to the server (port 1234 = 04D2) per state given."""
    p = tmp_path / "tcp"
    p.write_text("  sl  local_address rem_address   st\n" + "".join(
        f"   {i}: 0100007F:9C40 0100007F:04D2 {st} 0\n" for i, st in enumerate(states)))
    return str(p)


def test_a_squeezed_card_unloads_an_idle_model(monkeypatch, tmp_path):
    http, calls = _server(monkeypatch)
    note = loadguard.refit_if_squeezed(_smi([(6144, 1700), (16303, 350)]), http, _tcp(tmp_path, "06"))
    assert "350 MiB free" in note and ("http://127.0.0.1:1234/api/generate", {"model": "qwen", "keep_alive": 0}) in calls


def test_no_unload_with_room_a_request_in_flight_or_no_model(monkeypatch, tmp_path):
    http, calls = _server(monkeypatch)
    assert loadguard.refit_if_squeezed(_smi([(16303, 900)]), http, _tcp(tmp_path)) is None
    assert loadguard.refit_if_squeezed(_smi([(16303, 100)]), http, _tcp(tmp_path, "01")) is None  # mid-reply
    http2, calls2 = _server(monkeypatch, loaded=False)
    assert loadguard.refit_if_squeezed(_smi([(16303, 100)]), http2, _tcp(tmp_path)) is None
    assert not any(b for _, b in calls + calls2)


def test_no_nvidia_smi_means_no_action():
    def run(argv, **kw):
        raise FileNotFoundError(argv[0])
    assert loadguard.display_free_mib(run) is None
    assert loadguard.refit_if_squeezed(run) is None


# --- each Linux nvidia-smi run leaves about 21 objects in the Windows NVIDIA driver until a
# restart; 1.4 million of them made Windows lag (2026-12-16). So: ask seldom, with the Windows tool.

def test_the_card_is_not_asked_unless_an_idle_model_is_loaded(monkeypatch, tmp_path):
    seen = []

    def look(argv, **kw):
        seen.append(argv)
        return _smi([(16303, 900)])(argv, **kw)
    http, _ = _server(monkeypatch)
    loadguard.refit_if_squeezed(look, http, _tcp(tmp_path, "01"))  # mid-reply
    unloaded, _ = _server(monkeypatch, loaded=False)
    loadguard.refit_if_squeezed(look, unloaded, _tcp(tmp_path))
    monkeypatch.setattr(loadguard, "ollama_hosts", lambda *a, **k: [])
    loadguard.refit_if_squeezed(look, http, _tcp(tmp_path))
    assert seen == []
    _server(monkeypatch)
    loadguard.refit_if_squeezed(look, http, _tcp(tmp_path))
    assert len(seen) == 1


def test_the_windows_tool_comes_first(monkeypatch, tmp_path):
    exe = tmp_path / "nvidia-smi.exe"
    monkeypatch.delenv("MATES_NVIDIA_SMI", raising=False)
    assert loadguard.nvidia_smi(exe) == "nvidia-smi"  # not on WSL
    exe.write_text("")
    assert loadguard.nvidia_smi(exe) == str(exe)
    monkeypatch.setenv("MATES_NVIDIA_SMI", "/bin/false")
    assert loadguard.nvidia_smi(exe) == "/bin/false"


def test_windows_line_ends_are_read():
    def run(argv, **kw):
        out = "6144, 4919\r\n16303, 14530\r\n"
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")
    assert loadguard.display_free_mib(run) == 14530


# --- a loaded model when Windows runs short (2026-12-17): only when it lasts, and no thrashing

def _windows(free_mb):
    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, stdout=f"{free_mb * 1024}\r\n", stderr="")
    return run


def test_windows_short_unloads_only_after_five_minutes_and_then_holds_off(monkeypatch, tmp_path):
    http, calls = _server(monkeypatch)
    tcp, st, low = _tcp(tmp_path, "06"), {}, _windows(900)
    go = lambda t, run=low: loadguard.unload_if_windows_short(st, t, run, http, tcp)  # noqa: E731
    assert go(0) is None and go(30) is None  # asked at most once a minute
    assert go(240) is None  # short for 4 minutes: not yet
    note = go(300)
    assert note and "900 MB now" in note and "30 minutes" in note
    unloads = [b for _, b in calls if b]
    assert len(unloads) == 1
    assert go(1000) is None and go(2000) is None  # held off for 30 minutes
    assert len([b for _, b in calls if b]) == 1


def test_a_short_dip_or_a_reply_in_flight_does_not_unload(monkeypatch, tmp_path):
    http, calls = _server(monkeypatch)
    st = {}
    def go(t, free, tcp):
        return loadguard.unload_if_windows_short(st, t, _windows(free), http, tcp)
    idle, busy = _tcp(tmp_path, "06"), tmp_path / "busy"
    busy.write_text("  sl  local_address rem_address   st\n"
                    "   0: 0100007F:9C40 0100007F:04D2 01 0\n")
    busy = str(busy)
    assert go(0, 900, idle) is None and go(120, 9000, idle) is None  # recovered: the clock restarts
    assert go(240, 900, idle) is None and go(480, 900, idle) is None
    assert go(600, 900, busy) is None  # mid-reply: waits for a gap
    assert go(660, 900, idle)
    assert len([b for _, b in calls if b]) == 1


def test_the_hold_off_outlives_the_watchers_memory(monkeypatch, tmp_path):
    http, calls = _server(monkeypatch)
    monkeypatch.setattr(loadguard, "UNLOADED", tmp_path / "u.json")
    tcp, low = _tcp(tmp_path, "06"), _windows(900)
    loadguard.note_unload(0)  # a watcher unloaded, then was replaced (exec, lock taken over)
    st = {}
    for t in range(0, 1500, 60):
        assert loadguard.unload_if_windows_short(st, t, low, http, tcp) is None
    assert not [b for _, b in calls if b]


# --- after an unload for a Windows shortage: refusals name it, --wait-room waits for lasting room

def test_a_recent_unload_is_remembered_for_the_hold_off(tmp_path, monkeypatch):
    monkeypatch.setattr(loadguard, "UNLOADED", tmp_path / "u.json")
    assert loadguard.recent_unload() is None
    loadguard.note_unload(1000)
    assert loadguard.recent_unload(1000 + 600) == 10
    assert loadguard.recent_unload(1000 + loadguard.HOLD_OFF_S) is None


def test_wait_room_needs_three_minutes_of_room_in_a_row():
    t = [0.0]
    answers = iter([None, None, "short", None, None, None, None, None, None, None, None])

    def sleep(s):
        t[0] += s
    assert loadguard.wait_room(lambda: next(answers), sleep, lambda: t[0]) is None
    assert t[0] == 90 + 180  # the dip at 60 s restarted the count


def test_wait_room_gives_up_after_half_an_hour():
    t = [0.0]

    def sleep(s):
        t[0] += s
    assert loadguard.wait_room(lambda: "Windows short", sleep, lambda: t[0]) == "Windows short"
    assert t[0] == loadguard.WAIT_ROOM_MAX_S


def test_wait_room_runs_its_tick_on_each_look():
    t, ticks = [0.0], []

    def sleep(s):
        t[0] += s
    tick = lambda: ticks.append(t[0])  # noqa: E731
    assert loadguard.wait_room(lambda: None, sleep, lambda: t[0], tick) is None
    assert ticks == [0, 30, 60, 90, 120, 150, 180]
