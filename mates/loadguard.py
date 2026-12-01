"""CPU-load guard and model unload for Qwen work.

Wai, 2026-11-29 (the desktop lagged: the 27B model sat 16% on the CPU, three cores of
llama-server, CPU pressure at 40%): "avoid qwen when system load is high" and "should be a
global mates thing".

`check_load` is what `mates send` and `mates answer` call before they start Qwen generating.
The signal is CPU pressure stall information (/proc/pressure/cpu, the "some avg60" percent):
the 1-minute load average is a poor one here, since qBittorrent threads in disk wait push it
to ~20 with little CPU use. Only when PSI cannot be read does it fall back to the load average.

`unload_model` asks Ollama to drop the model from memory once no pane has Qwen work left,
instead of leaving it loaded for the server's OLLAMA_KEEP_ALIVE (60 minutes). Best effort:
it never raises.
"""
import contextlib
import json
import os
import subprocess
import urllib.request
from pathlib import Path

# MATES_PSI_CPU / MATES_LOADAVG: other files to read, so tests that run mates as a command do not
# depend on how busy the machine running them is.
PSI_CPU = Path(os.environ.get("MATES_PSI_CPU", "/proc/pressure/cpu"))
LOADAVG = Path(os.environ.get("MATES_LOADAVG", "/proc/loadavg"))
PROC = Path("/proc")
PRESSURE_MAX = 10.0  # percent of the last 60 s some task waited for a CPU; above it Qwen is skipped
LOADAVG_PER_CORE_MAX = 0.75  # fallback when PSI is unreadable: 1-minute loadavg over this * cores


def _psi_some_avg60():
    for field in PSI_CPU.read_text().splitlines()[0].split():
        if field.startswith("avg60="):
            return float(field[len("avg60="):])
    raise ValueError("no avg60 in " + str(PSI_CPU))


def load_refusal():
    """None when the machine has room for Qwen, else the one-line reason it does not."""
    try:
        pressure = _psi_some_avg60()
    except (OSError, ValueError, IndexError):
        try:
            load = float(LOADAVG.read_text().split()[0])
        except (OSError, ValueError, IndexError):
            return None  # no reading at all: do not block work on a guess
        cores = os.cpu_count() or 1
        if load > LOADAVG_PER_CORE_MAX * cores:
            return (f"system load is high (1-minute load average {load:.2f} on {cores} cores; CPU pressure "
                    "unreadable)")
        return None
    if pressure > PRESSURE_MAX:
        return f"CPU pressure is high ({pressure:.1f}% over the last 60 s, limit {PRESSURE_MAX:g}%)"
    return None


def ollama_hosts(proc=None, uid=None):
    """host:port of each of this user's `ollama serve` processes that carries OLLAMA_HOST
    (bin/qwen starts its private server with one; this is how it finds it, too)."""
    proc = PROC if proc is None else proc
    uid = os.getuid() if uid is None else uid
    found = []
    try:
        pids = [p for p in proc.iterdir() if p.name.isdigit()]
    except OSError:
        return found
    for p in pids:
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
                host = kv[len(b"OLLAMA_HOST="):].decode(errors="replace").removeprefix("http://")
                if host:
                    found.append(host)
    return found


def _http(url, body=None):
    # url is always http://<host:port of Qwen's own Ollama>/api/..., built in unload_model
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),  # noqa: S310
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:  # noqa: S310
        return json.loads(r.read() or b"{}")


def unload_model(hosts=None, http=_http):
    """Unload every model loaded on Qwen's Ollama (its model name comes from /api/ps, so it is
    right whatever QWEN_MODEL was). Returns one line saying what happened; never raises."""
    try:
        hosts = ollama_hosts() if hosts is None else hosts
        if not hosts:
            return "no Qwen model server running; nothing to unload"
        names = []
        for host in hosts:
            for m in http(f"http://{host}/api/ps").get("models") or []:
                name = m.get("name") or m.get("model")
                if name:
                    http(f"http://{host}/api/generate", {"model": name, "keep_alive": 0})
                    names.append(name)
        return f"unloaded the Qwen model ({', '.join(names)}) from memory" if names else "no Qwen model loaded"
    except Exception as e:  # best effort: a failed unload must never fail the command
        return f"could not unload the Qwen model ({type(e).__name__}: {e}); it unloads itself after its keep-alive"


# The model's fit (how many layers each card takes, with LLAMA_ARG_FIT_TARGET left free) is set
# when it loads. When Windows later takes more of the display card (4.9 GB on 2026-12-01, against
# 1.3 GB the day before), the card overfills and generation fell from 7 to 2.4 tokens/s (and to 0.4
# mid-task). Unloading between requests makes the next load fit around what the card has now.
SQUEEZE_MIB = int(os.environ.get("MATES_VRAM_SQUEEZE_MIB", "400"))
NVIDIA_SMI = os.environ.get("MATES_NVIDIA_SMI", "nvidia-smi")


def display_free_mib(run=subprocess.run):
    """Free MiB on the card with the most memory (the RTX 5070 Ti here, which drives the screens),
    or None when nvidia-smi cannot say."""
    try:
        out = run([NVIDIA_SMI, "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"],
                  capture_output=True, text=True, timeout=10).stdout
        cards = [tuple(int(x) for x in line.split(",")) for line in out.splitlines() if line.strip()]
        return max(cards)[1] if cards else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def in_flight(hosts, tcp="/proc/net/tcp"):
    """How many connections to Qwen's Ollama are open: the relay opens one per request and closes it
    after the reply (Connection: close), so 0 means no request is being answered right now."""
    ports = {f"{int(h.rsplit(':', 1)[1]):04X}" for h in hosts}
    n = 0
    with contextlib.suppress(OSError), open(tcp) as f:
        next(f, None)
        for line in f:
            p = line.split()
            # an established connection whose far end is the server (the relay's side of it)
            if len(p) > 3 and p[3] == "01" and p[2].rsplit(":", 1)[1] in ports:
                n += 1
    return n


def refit_if_squeezed(run=subprocess.run, http=_http, tcp="/proc/net/tcp"):
    """Unload Qwen's model when the display card is down to SQUEEZE_MIB free and no request is being
    answered, even in the middle of a task: the next request reloads it in about a minute, fitted to
    what the card has now, instead of running at a fifth of its speed. Returns a line, or None."""
    try:
        free = display_free_mib(run)
        if free is None or free >= SQUEEZE_MIB:
            return None
        hosts = ollama_hosts()
        if not hosts or in_flight(hosts, tcp) or not any(http(f"http://{h}/api/ps").get("models") for h in hosts):
            return None
        return f"display card down to {free} MiB free: {unload_model(hosts, http)}, so the next load fits around it"
    except Exception:  # best effort, like unload_model
        return None
