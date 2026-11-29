import json
import os

import pytest

import loadguard


def _psi(tmp_path, monkeypatch, avg60):
    f = tmp_path / "psi-high"
    f.write_text(f"some avg10=1.00 avg60={avg60:.2f} avg300=40.00 total=123\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n")
    monkeypatch.setattr(loadguard, "PSI_CPU", f)


def test_threshold_is_a_constant():
    assert loadguard.PRESSURE_MAX == 10.0


def test_refuses_above_threshold(tmp_path, monkeypatch):
    _psi(tmp_path, monkeypatch, 10.5)
    msg = loadguard.load_refusal()
    assert msg and "10.5" in msg


def test_allows_at_and_below_threshold(tmp_path, monkeypatch):
    _psi(tmp_path, monkeypatch, 10.0)
    assert loadguard.load_refusal() is None
    _psi(tmp_path, monkeypatch, 2.0)
    assert loadguard.load_refusal() is None


def test_unreadable_psi_falls_back_to_loadavg(tmp_path, monkeypatch):
    monkeypatch.setattr(loadguard, "PSI_CPU", tmp_path / "missing")
    monkeypatch.setattr(os, "cpu_count", lambda: 12)
    la = tmp_path / "la"
    monkeypatch.setattr(loadguard, "LOADAVG", la)
    la.write_text("9.01 5.00 5.00 1/1 1\n")  # over 0.75 * 12 = 9
    msg = loadguard.load_refusal()
    assert msg and "9.01" in msg and "unreadable" in msg
    la.write_text("8.99 5.00 5.00 1/1 1\n")
    assert loadguard.load_refusal() is None


def test_nothing_readable_does_not_block(tmp_path, monkeypatch):
    monkeypatch.setattr(loadguard, "PSI_CPU", tmp_path / "missing")
    monkeypatch.setattr(loadguard, "LOADAVG", tmp_path / "missing2")
    assert loadguard.load_refusal() is None


def test_unload_posts_keep_alive_zero_for_each_loaded_model():
    calls = []

    def http(url, body=None):
        calls.append((url, body))
        return {"models": [{"name": "qwen3.8-27b"}]} if url.endswith("/api/ps") else {}
    line = loadguard.unload_model(["127.0.0.1:44965"], http)
    assert calls == [("http://127.0.0.1:44965/api/ps", None),
                     ("http://127.0.0.1:44965/api/generate", {"model": "qwen3.8-27b", "keep_alive": 0})]
    assert "unloaded" in line and "qwen3.8-27b" in line


def test_unload_never_raises():
    def boom(url, body=None):
        raise OSError("connection refused")
    line = loadguard.unload_model(["127.0.0.1:1"], boom)
    assert "could not unload" in line and "connection refused" in line
    assert "nothing to unload" in loadguard.unload_model([], boom)


def test_ollama_hosts_reads_a_servers_environ(tmp_path):
    proc = tmp_path / "proc"
    for pid, argv, env in (("101", "/usr/bin/ollama\0serve\0", "A=1\0OLLAMA_HOST=127.0.0.1:44965\0"),
                           ("102", "/usr/bin/ollama\0run\0", "OLLAMA_HOST=127.0.0.1:1\0"),
                           ("103", "/usr/bin/ollama\0serve\0", "A=1\0")):
        (proc / pid).mkdir(parents=True)
        (proc / pid / "cmdline").write_bytes(argv.encode())
        (proc / pid / "environ").write_bytes(env.encode())
    assert loadguard.ollama_hosts(proc, os.getuid()) == ["127.0.0.1:44965"]
