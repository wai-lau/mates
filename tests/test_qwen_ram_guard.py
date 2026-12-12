"""bin/qwen-server.sh ram_ok: a new Qwen server refuses to start when RAM is short."""
import pathlib
import subprocess

SERVER = pathlib.Path(__file__).resolve().parent.parent / "bin" / "qwen-server.sh"


def ram_ok(tmp_path, avail_kb, need_mb=None, meminfo=True):
    env = {"PATH": "/usr/bin:/bin"}
    if meminfo:
        f = tmp_path / "meminfo"
        f.write_text(f"MemTotal:       36000000 kB\nMemAvailable:   {avail_kb} kB\n")
        env["QWEN_MEMINFO"] = str(f)
    else:
        env["QWEN_MEMINFO"] = str(tmp_path / "missing")
    if need_mb is not None:
        env["QWEN_MIN_RAM_MB"] = str(need_mb)
    return subprocess.run(["bash", "-c", f'source "{SERVER}"; ram_ok'],
                          env=env, capture_output=True, text=True)


def test_refuses_under_default(tmp_path):
    r = ram_ok(tmp_path, 8 * 1024 * 1024)  # 8 GB available, default needs 12 GB
    assert r.returncode == 1
    assert "8192 MB" in r.stderr and "12288 MB" in r.stderr


def test_starts_with_enough(tmp_path):
    assert ram_ok(tmp_path, 20 * 1024 * 1024).returncode == 0


def test_override_lowers_the_bar(tmp_path):
    assert ram_ok(tmp_path, 8 * 1024 * 1024, need_mb=4096).returncode == 0


def test_unreadable_meminfo_fails_open(tmp_path):
    assert ram_ok(tmp_path, 0, meminfo=False).returncode == 0


def test_start_server_calls_the_guard_before_starting():
    src = SERVER.read_text()
    body = src[src.index("start_server() {"):]
    assert body.index("ram_ok || exit 1") < body.index("ollama serve")
