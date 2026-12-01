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
