import os
import subprocess
import sys
from pathlib import Path

import loadguard
import pytest


def _psi(tmp_path, monkeypatch, avg60):
    f = tmp_path / "psi-high"
    f.write_text(f"some avg10=1.00 avg60={avg60:.2f} avg300=40.00 total=123\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n")
    monkeypatch.setattr(loadguard, "PSI_CPU", f)


def test_threshold_is_a_constant():
    # 2026-12-13: CPU only when saturated (Qwen4 runs mostly on the GPUs; measured in loadguard)
    assert loadguard.PRESSURE_MAX == 70.0


def test_refuses_above_threshold(tmp_path, monkeypatch):
    _psi(tmp_path, monkeypatch, 70.5)
    msg = loadguard.load_refusal()
    assert msg and "70.5" in msg


def test_allows_at_and_below_threshold(tmp_path, monkeypatch):
    _psi(tmp_path, monkeypatch, 70.0)
    assert loadguard.load_refusal() is None
    _psi(tmp_path, monkeypatch, 25.0)  # refused under the old 10% bar
    assert loadguard.load_refusal() is None


def test_unreadable_psi_falls_back_to_loadavg(tmp_path, monkeypatch):
    monkeypatch.setattr(loadguard, "PSI_CPU", tmp_path / "missing")
    monkeypatch.setattr(os, "cpu_count", lambda: 12)
    la = tmp_path / "la"
    monkeypatch.setattr(loadguard, "LOADAVG", la)
    la.write_text("10.81 5.00 5.00 1/1 1\n")  # over 0.9 * 12 = 10.8
    msg = loadguard.load_refusal()
    assert msg and "10.81" in msg and "unreadable" in msg
    la.write_text("10.79 5.00 5.00 1/1 1\n")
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


@pytest.mark.parametrize("why", ["armed", "last reply", "no script", "no model", "busy",
                                 "it fails"])
def test_a_script_may_use_the_model_once_before_it_goes(tmp_path, monkeypatch, why):
    script, started = tmp_path / "before-unload", []
    if why != "no script":
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
    monkeypatch.setattr(loadguard, "BEFORE_UNLOAD", script)
    monkeypatch.setattr(loadguard, "ollama_hosts", lambda: ["127.0.0.1:1"])
    slept = []  # Qwen's last reply ends after 3 s
    monkeypatch.setattr(loadguard, "in_flight", lambda hosts: int(
        why == "busy" or (why == "last reply" and len(slept) < 3)))
    monkeypatch.setattr(loadguard, "unload_model", lambda: "unloaded")

    def start(argv, **_):
        if why == "it fails":
            raise OSError("no exec")
        started.append(argv)
    http = _ps([] if why == "no model" else [{"name": "q"}])
    said = [loadguard.end_of_work(http, start, slept.append) for _ in range(2)]
    aside = str(tmp_path / "before-unload.started")
    assert started == ([[aside]] if why in {"armed", "last reply"} else [])
    assert said[1] == "unloaded" and (aside in said[0]) == bool(started)


def test_ollama_hosts_reads_a_servers_environ(tmp_path):
    proc = tmp_path / "proc"
    for pid, argv, env in (("101", "/usr/bin/ollama\0serve\0", "A=1\0OLLAMA_HOST=127.0.0.1:44965\0"),
                           ("102", "/usr/bin/ollama\0run\0", "OLLAMA_HOST=127.0.0.1:1\0"),
                           ("103", "/usr/bin/ollama\0serve\0", "A=1\0")):
        (proc / pid).mkdir(parents=True)
        (proc / pid / "cmdline").write_bytes(argv.encode())
        (proc / pid / "environ").write_bytes(env.encode())
    assert loadguard.ollama_hosts(proc, os.getuid()) == ["127.0.0.1:44965"]


# --- the resources Qwen4 uses (2026-12-13): RAM and display-card memory before a load, how busy
# the display card is with other work


def _smi(total_free_util):
    """A fake nvidia-smi answering both the memory and the utilisation queries."""
    def run(argv, **_):
        q = argv[1]
        rows = []
        for total, free, util in total_free_util:
            rows.append(f"{total}, {free}" if "memory.free" in q else f"{total}, {util}")
        return type("R", (), {"stdout": "\n".join(rows) + "\n"})()
    return run


def _ps(models):
    return lambda url, body=None: {"models": models}


def _mem(tmp_path, monkeypatch, avail_mb):
    f = tmp_path / "meminfo"
    f.write_text(f"MemTotal: 37748736 kB\nMemAvailable: {avail_mb * 1024} kB\n")
    monkeypatch.setattr(loadguard, "MEMINFO", f)


def _quiet(tmp_path, monkeypatch, hosts=("127.0.0.1:5000",)):
    _psi(tmp_path, monkeypatch, 5.0)
    monkeypatch.setattr(loadguard, "ollama_hosts", lambda: list(hosts))
    monkeypatch.setattr(loadguard.time, "sleep", lambda s: None)
    _mem(tmp_path, monkeypatch, 30000)


def test_low_ram_refuses_a_load(tmp_path, monkeypatch):
    _quiet(tmp_path, monkeypatch)
    _mem(tmp_path, monkeypatch, 8000)
    msg = loadguard.load_refusal(run=_smi([(16303, 14000, 0)]), http=_ps([]))
    assert msg and "8000 MB" in msg and "12288" in msg


def test_low_ram_is_fine_when_the_model_is_loaded(tmp_path, monkeypatch):
    _quiet(tmp_path, monkeypatch)
    _mem(tmp_path, monkeypatch, 8000)
    assert loadguard.load_refusal(run=_smi([(16303, 2000, 0)]), http=_ps([{"name": "q"}])) is None


def test_full_display_card_refuses_a_load(tmp_path, monkeypatch):
    _quiet(tmp_path, monkeypatch)
    msg = loadguard.load_refusal(run=_smi([(6144, 6000, 0), (16303, 3000, 0)]), http=_ps([]))
    assert msg and "3000 MiB" in msg


def _tcp(tmp_path):
    """A /proc/net/tcp with one open request to the server on port 5000 (0x1388)."""
    f = tmp_path / "tcp"
    f.write_text("  sl  local rem st\n   0: 0100007F:9C40 0100007F:1388 01 0\n")
    return str(f)


def test_qwens_own_load_is_not_another_app(tmp_path, monkeypatch):
    """Ollama lists no model while it loads one, and the card is already filling with it."""
    _quiet(tmp_path, monkeypatch)
    _mem(tmp_path, monkeypatch, 8000)
    card = _smi([(16303, 2514, 90)])
    assert loadguard.load_refusal(run=card, http=_ps([]), tcp=_tcp(tmp_path)) is None

    def slow(url, body=None):
        raise TimeoutError
    assert loadguard.load_refusal(run=card, http=slow, tcp=_tcp(tmp_path)) is None
    assert loadguard.load_refusal(run=card, http=_ps([]), tcp=str(tmp_path / "none"))


def test_a_full_card_names_what_holds_it(tmp_path, monkeypatch):
    _quiet(tmp_path, monkeypatch)
    smi = _smi([(16303, 3000, 0)])
    rows = ("0x1_0xa\t2048\tvmwp\r\n0x1_0xb\t9216\tchrome\r\n0x1_0xb\t1024\tchrome\r\n"
            "0x1_0xb\t3072\tvmwp\r\n")

    def run(argv, **kw):
        if "powershell" in argv[0]:
            return type("R", (), {"stdout": rows})()
        return smi(argv, **kw)
    msg = loadguard.load_refusal(run=run, http=_ps([]), tcp=str(tmp_path / "none"))
    assert "held by chrome 10.0 GB, programs in WSL 3.0 GB" in msg and "\n" not in msg
    msg = loadguard.load_refusal(run=smi, http=_ps([]), tcp=str(tmp_path / "none"))
    assert "another app holds it" in msg  # Windows could not say


def test_busy_display_card_refuses(tmp_path, monkeypatch):
    _quiet(tmp_path, monkeypatch)
    msg = loadguard.load_refusal(run=_smi([(6144, 6000, 0), (16303, 14000, 95)]), http=_ps([]),
                                 tcp=str(tmp_path / "no-tcp"))
    assert msg and "95% busy" in msg


def test_busy_with_qwens_own_reply_is_not_other_work(tmp_path, monkeypatch):
    _quiet(tmp_path, monkeypatch)
    monkeypatch.setattr(loadguard, "in_flight", lambda hosts, tcp=None: 1)
    assert loadguard.load_refusal(run=_smi([(16303, 2000, 99)]), http=_ps([{"name": "q"}])) is None


def test_no_gpu_reading_does_not_block(tmp_path, monkeypatch):
    _quiet(tmp_path, monkeypatch)
    none = lambda argv, **_: type("R", (), {"stdout": ""})()  # noqa: E731
    assert loadguard.load_refusal(run=none, http=_ps([])) is None


# --- what a stalled pane's report says about the CPU


def test_stall_threshold_sits_between_the_healthy_reading_and_the_starved_one():
    assert loadguard.STALL_PRESSURE == 55.0  # 18% wrote at full speed; a pane starved near 61%


def test_stall_advice_turns_at_the_threshold(tmp_path, monkeypatch):
    _psi(tmp_path, monkeypatch, 54.9)
    note, line = loadguard.stall_report(2, 31, True)
    assert note == "busy but silent for 31 minutes; CPU pressure 54.9% over the last 60 s"
    assert "`mates discard 2 --share P`" in line and "\n" not in line
    _psi(tmp_path, monkeypatch, 55.0)
    note, line = loadguard.stall_report(2, 31, True)
    assert "55.0%" in note and "55.0%" in line
    assert "`mates wait 2`" in line and "discard" not in line and "\n" not in line


def test_stall_advice_for_a_chat_never_says_discard(tmp_path, monkeypatch):
    for pct in (10.0, 80.0):
        _psi(tmp_path, monkeypatch, pct)
        assert "discard" not in loadguard.stall_report(2, 31, False)[1]
    _psi(tmp_path, monkeypatch, 10.0)
    assert "`mates interrupt 2`" in loadguard.stall_report(2, 31, False)[1]


def test_stall_falls_back_to_the_load_average(tmp_path, monkeypatch):
    monkeypatch.setattr(loadguard, "PSI_CPU", tmp_path / "missing")
    monkeypatch.setattr(os, "cpu_count", lambda: 12)
    la = tmp_path / "la"
    monkeypatch.setattr(loadguard, "LOADAVG", la)
    la.write_text("10.81 5.00 5.00 1/1 1\n")  # over 0.9 * 12 = 10.8
    note, line = loadguard.stall_report(2, 31, True)
    assert "10.81 on 12 cores" in note and "10.81 on 12 cores" in line and "discard" not in line
    la.write_text("10.79 5.00 5.00 1/1 1\n")
    assert "discard" in loadguard.stall_report(2, 31, True)[1]


def test_stall_says_when_no_reading_can_be_taken(tmp_path, monkeypatch):
    monkeypatch.setattr(loadguard, "PSI_CPU", tmp_path / "missing")
    monkeypatch.setattr(loadguard, "LOADAVG", tmp_path / "missing2")
    note, line = loadguard.stall_report(2, 31, True)
    assert "CPU pressure unreadable" in note and "CPU pressure unreadable" in line
    assert "discard" in line


def test_mates_run_as_a_command_can_be_kept_off_the_real_model_server(tmp_path):
    """The end-to-end tests unloaded the live model in the middle of another lead's work
    (2026-12-17): they run mates as its own program, which no monkeypatch reaches."""
    code = "import loadguard; print(loadguard.PROC, loadguard.ollama_hosts())"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         cwd=Path(loadguard.__file__).parent,
                         env={**os.environ, "MATES_PROC": str(tmp_path)}).stdout
    assert out == f"{tmp_path} []\n"


def test_little_windows_memory_refuses_a_load(tmp_path, monkeypatch):
    """WSL's own figure said 22 GB while Windows had 1.1 GB free (2026-12-17)."""
    _quiet(tmp_path, monkeypatch)
    smi = _smi([(16303, 14000, 0)])

    def run(free_kb):
        def go(argv, **kw):
            if "Win32_OperatingSystem" in " ".join(argv):
                return type("R", (), {"stdout": f"{free_kb}\r\n"})()
            return smi(argv, **kw)
        return go
    none = str(tmp_path / "none")
    msg = loadguard.load_refusal(run=run(1043464), http=_ps([]), tcp=none)
    assert msg and "Windows has only 1019 MB" in msg and "\n" not in msg
    assert loadguard.load_refusal(run=run(8 * 1024 * 1024), http=_ps([]), tcp=none) is None
    assert loadguard.load_refusal(run=run(1043464), http=_ps([{"name": "q"}]), tcp=none) is None
