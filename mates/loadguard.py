"""Resource guard and model unload for Qwen work.

Wai, 2026-11-29 (the desktop lagged: the 27B model sat 16% on the CPU): avoid Qwen when system
load is high. Wai, 2026-12-13: the bar is on the resources Qwen uses. Qwen4-35B-A3B runs mostly on
the GPUs (about 12.6 GB on the 5070 Ti) with about 11 GB of expert weights in RAM, so the guard
checks those: free RAM and display-card memory before the model loads, how busy the display card
is with other work, and the CPU only when it is saturated (measured 2026-12-13: at 63% CPU
pressure Qwen wrote 10.8 tok/s and slowed the busy work by nothing measurable; with every core
busy, 76-79%, it fell to 3.3 tok/s).

`load_refusal` is what `mates send`, `mates answer` and `mates add` call before they start Qwen.
CPU pressure is the PSI "some avg60" percent (/proc/pressure/cpu); the 1-minute load average is a
poor signal here (qBittorrent threads in disk wait push it to ~20 with little CPU use), so it is
only a fallback when PSI cannot be read. A reading that cannot be taken never blocks work.

`unload_model` asks Ollama to drop the model from memory once no pane has Qwen work left,
instead of leaving it loaded for the server's OLLAMA_KEEP_ALIVE (60 minutes). Best effort:
it never raises.
"""
import contextlib
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

# MATES_PSI_CPU / MATES_LOADAVG: other files to read, so tests that run mates as a command do not
# depend on how busy the machine running them is.
PSI_CPU = Path(os.environ.get("MATES_PSI_CPU", "/proc/pressure/cpu"))
LOADAVG = Path(os.environ.get("MATES_LOADAVG", "/proc/loadavg"))
PROC = Path(os.environ.get("MATES_PROC", "/proc"))  # an empty folder hides the real model server
MEMINFO = Path(os.environ.get("MATES_MEMINFO", "/proc/meminfo"))
PRESSURE_MAX = 70.0  # CPU saturated: % of the last 60 s some task waited for a CPU (see docstring)
LOADAVG_PER_CORE_MAX = 0.9  # fallback when PSI is unreadable: 1-minute loadavg over this * cores
# At or above this, a silent pane is more likely starved than stuck. Qwen wrote 13.6 tok/s at 18%
# pressure, 10.8 at 63% and 3.3 at 76-79%, yet a pane once sat silent for an hour near 61%. So the
# bar is a little under 61, as the reading wobbles, and far above a healthy 18. It only picks the
# advice: waiting once too often costs minutes, a wrong discard costs the task.
STALL_PRESSURE = 55.0
RAM_NEED_MB = 12288  # free RAM a load needs: about 11 GB of the model sits in RAM (as bin/qwen)
# Windows' own free memory before a load (2026-12-17: WSL reported 22 GB available while Windows
# had 1.1 GB free and the desktop lagged); WSL's MemAvailable cannot see that.
WINDOWS_FREE_MIN_MB = 4096
# While a big game is open Windows packs much of what Linux uses (Memory Compression). A load
# touches it, and it unpacks into Windows' free memory: 7.1 GB free, 24 GB of Linux's packed
# (2027-01-01). A load took at most 10.6 GB from Windows (83 loads, 2026-12-15 to 12-31); this
# much must stay.
LOAD_TAKES_MB = 11264
WINDOWS_LEFT_MIN_MB = 2048
VRAM_NEED_MIB = 4096  # display-card memory a load needs at least: less means another app holds it
GPU_BUSY_MAX = 80  # % utilisation of the display card by other work, with no Qwen request in flight
# Repos whose leads run Qwen whenever they need it, past Claude-first and this guard (owner
# decision, 2026-12-13): one repo path per line, local only, since the names are private.
QWEN_ALWAYS = (Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
               / "mates" / "qwen-always")
# Repos where the owner allows no Qwen, in the same form: their log rows say so (`no_qwen`), so the
# retro does not read them as work kept from Qwen. Nothing is refused there.
QWEN_NEVER = QWEN_ALWAYS.with_name("qwen-never")


def _psi_some_avg60():
    for field in PSI_CPU.read_text().splitlines()[0].split():
        if field.startswith("avg60="):
            return float(field[len("avg60="):])
    raise ValueError("no avg60 in " + str(PSI_CPU))


def qwen_always(root):
    """True when `root` is listed in QWEN_ALWAYS."""
    return _listed(QWEN_ALWAYS, root)


def qwen_never(root):
    """True when `root` is listed in QWEN_NEVER."""
    return _listed(QWEN_NEVER, root)


def _listed(path, root):
    """True when `root` is a line of the file `path` (a missing or unreadable one lists none)."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return False
    want = os.path.realpath(str(root))
    return any(ln.strip() and os.path.realpath(os.path.expanduser(ln.strip())) == want
               for ln in lines if not ln.lstrip().startswith("#"))


def _cpu_reading():
    """(CPU pressure %, None), else (None, 1-minute load average), else (None, None)."""
    with contextlib.suppress(OSError, ValueError, IndexError):
        return _psi_some_avg60(), None
    with contextlib.suppress(OSError, ValueError, IndexError):
        return None, float(LOADAVG.read_text().split()[0])
    return None, None


def stall_report(n, minutes, has_task):
    """(notification text, stderr line) for pane `n`, busy but silent for `minutes`: the CPU reading
    tells a starved model from a stuck one, and the advice follows it."""
    pressure, load = _cpu_reading()
    cores = os.cpu_count() or 1
    if pressure is not None:
        cpu = f"CPU pressure {pressure:.1f}% over the last 60 s"
        starved = pressure >= STALL_PRESSURE
    elif load is not None:
        cpu = f"CPU pressure unreadable, 1-minute load average {load:.2f} on {cores} cores"
        starved = load > LOADAVG_PER_CORE_MAX * cores
    else:
        cpu, starved = "CPU pressure unreadable", False
    if starved:
        advice = (f"Qwen is probably starved, not stuck: once the load drops, give it a few "
                  f"minutes to write, then `mates wait {n}` again")
    elif has_task:
        advice = f"`mates discard {n} --share P` and do it yourself"
    else:
        advice = f"no task is open on it; `mates interrupt {n}` stops the reply"
    return (f"busy but silent for {minutes} minutes; {cpu}",
            f"mates: Qwen pane {n} reads busy but OpenCode wrote nothing for {minutes} minutes "
            f"({cpu}); {advice}")


def _cpu_refusal():
    pressure, load = _cpu_reading()
    if pressure is None:
        if load is None:
            return None  # no reading at all: do not block work on a guess
        cores = os.cpu_count() or 1
        if load > LOADAVG_PER_CORE_MAX * cores:
            return (f"the CPU is saturated (1-minute load average {load:.2f} on {cores} cores; CPU "
                    "pressure unreadable)")
        return None
    if pressure > PRESSURE_MAX:
        return (f"the CPU is saturated ({pressure:.1f}% pressure over the last 60 s, limit "
                f"{PRESSURE_MAX:g}%): Qwen's experts run on it and would crawl")
    return None


def _meminfo_mb(name):
    for line in MEMINFO.read_text().splitlines():
        if line.startswith(name + ":"):
            return int(line.split()[1]) // 1024
    raise ValueError("no " + name)


def _mem_available_mb():
    return _meminfo_mb("MemAvailable")


def display_busy_pct(run=None, samples=3):
    """Lowest utilisation % of the card with the most memory over a few samples, or None."""
    run, seen = run or subprocess.run, []
    for k in range(samples):
        try:
            out = run([NVIDIA_SMI, "--query-gpu=memory.total,utilization.gpu",
                       "--format=csv,noheader,nounits"], capture_output=True, text=True,
                      timeout=10, stdin=subprocess.DEVNULL).stdout
            cards = [tuple(int(x) for x in ln.split(",")) for ln in out.splitlines() if ln.strip()]
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        if not cards:
            return None
        seen.append(max(cards)[1])
        if k + 1 < samples:
            time.sleep(0.5)
    return min(seen)


POWERSHELL = os.environ.get("MATES_POWERSHELL",  # tests name a missing file: no Windows reading
                            "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
HOLDERS_PS = r"""(Get-Counter '\GPU Process Memory(*)\Dedicated Usage' -EA SilentlyContinue).
CounterSamples | ? CookedValue -gt 300MB | % {
if ($_.InstanceName -match 'pid_(\d+)_luid_(\w+)_phys') { $m = $matches;
$name = (Get-Process -Id $m[1]).ProcessName;
"$($m[2])`t$([int]($_.CookedValue/1MB))`t$name" } }"""
HOLDER_NAMES = {"vmwp": "programs in WSL", "dwm": "the Windows desktop"}


MEMORY_PS = ('"$((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory) '
             '$((Get-Process vmmemWSL -EA SilentlyContinue).WorkingSet64)"')


def windows_memory_mb(run=subprocess.run):
    """(Windows' available RAM, what it holds for Linux) in MB, each None off WSL or when it cannot
    say (about 2 s: asked only before a load)."""
    free = held = None
    if not Path(POWERSHELL).exists() and run is subprocess.run:
        return free, held
    with contextlib.suppress(OSError, ValueError, IndexError, subprocess.SubprocessError):
        out = run([POWERSHELL, "-NoProfile", "-Command", MEMORY_PS], capture_output=True,
                  text=True, timeout=15, stdin=subprocess.DEVNULL).stdout.split()
        free = int(out[0]) // 1024
        held = (int(out[1]) >> 20) or None
    return free, held


def windows_free_mb(run=subprocess.run):
    return windows_memory_mb(run)[0]


def windows_short(run=subprocess.run):
    """Why Windows has no room for a load, or None: too little is free, or too little would be
    once the load has unpacked what Windows packed of Linux's memory."""
    free, held = windows_memory_mb(run)
    if free is None:
        return None
    if free < WINDOWS_FREE_MIN_MB:
        return (f"Windows has only {free} MB of RAM free (at least {WINDOWS_FREE_MIN_MB} MB "
                "before the model loads, or the desktop lags)")
    if held is None:
        return None
    packed = _meminfo_mb("MemTotal") - _meminfo_mb("MemFree") - held
    if free - min(LOAD_TAKES_MB, packed) >= WINDOWS_LEFT_MIN_MB:
        return None
    return (f"Windows has {free} MB of RAM free but has packed away {packed} MB of Linux's (a big "
            "game does that), and the model would take it back: the game and the desktop would lag")


def card_holders(run=subprocess.run):
    """What holds the most display-card memory, for a refusal (Windows takes about 2 s to say, so
    nothing else asks): "held by chrome 5.1 GB, ..."; "another app holds it" when it cannot say."""
    cards = {}
    with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
        out = run([POWERSHELL, "-NoProfile", "-Command", HOLDERS_PS.replace("\n", " ")],
                  capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL).stdout
        for line in out.splitlines():
            card, mib, name = [*line.strip().split("\t"), "", ""][:3]
            if name:
                held = cards.setdefault(card, {})
                held[name] = held.get(name, 0) + int(mib)
    if not cards:
        return "another app holds it"
    # A refusal means over 12 GB is in use on the display card: more than the other card has.
    held = max(cards.values(), key=lambda c: sum(c.values()))
    top = sorted(held.items(), key=lambda kv: -kv[1])[:3]
    return "held by " + ", ".join(f"{HOLDER_NAMES.get(k, k)} {v / 1024:.1f} GB" for k, v in top)


def load_refusal(run=None, http=None, tcp="/proc/net/tcp"):
    """None when the machine has room for Qwen, else the one-line reason it does not."""
    run, http = run or subprocess.run, http or _http  # defined further down
    if reason := _cpu_refusal():
        return reason
    hosts, loaded = ollama_hosts(), False
    with contextlib.suppress(Exception):
        loaded = any(http(f"http://{h}/api/ps").get("models") for h in hosts)
    # Ollama lists a model only once it has loaded. A request in flight with none listed is Qwen's
    # own load (about a minute), and what fills the card then is Qwen (a chat was refused over it,
    # 2026-12-15).
    replying = bool(hosts and in_flight(hosts, tcp))
    if not loaded and not replying:  # a load needs RAM and display-card memory
        with contextlib.suppress(OSError, ValueError):
            if (avail := _mem_available_mb()) < RAM_NEED_MB:
                return (f"only {avail} MB of RAM is free and the model needs {RAM_NEED_MB} MB to "
                        "load; close an app (qBittorrent, a browser)")
        with contextlib.suppress(OSError, ValueError):
            if short := windows_short(run):
                return short
        free = display_free_mib(run)
        if free is not None and free < VRAM_NEED_MIB:
            return (f"the display card has only {free} MiB free ({card_holders(run)}); the model "
                    f"needs at least {VRAM_NEED_MIB} MiB there")
    if not replying:  # busy with Qwen's own reply is not other work
        busy = display_busy_pct(run)
        if busy is not None and busy > GPU_BUSY_MAX:
            return f"the display card is {busy}% busy with other work (limit {GPU_BUSY_MAX}%)"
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
    right whatever QWEN_MODEL was), its place in the conversation saved first (place.py). Returns
    one line saying what happened; never raises."""
    import place  # it reads this module
    try:
        hosts = ollama_hosts() if hosts is None else hosts
        if not hosts:
            return "no Qwen model server running; nothing to unload"
        names = []
        for host in hosts:
            for m in http(f"http://{host}/api/ps").get("models") or []:
                name = m.get("name") or m.get("model")
                if name:
                    if not in_flight([host]):  # a save waits for the reply that runs
                        place.save(host)
                    http(f"http://{host}/api/generate", {"model": name, "keep_alive": 0})
                    names.append(name)
        return f"unloaded the Qwen model ({', '.join(names)}) from memory" if names else "no Qwen model loaded"
    except Exception as e:  # best effort: a failed unload must never fail the command
        return f"could not unload the Qwen model ({type(e).__name__}: {e}); it unloads itself after its keep-alive"


QWEN_STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "qwen"
LAST_REPLY_S = 30  # Qwen may still be writing the end of its last reply when its task is closed


def end_of_work(sleep=time.sleep):
    """Qwen's work is over: unload the model, once its last reply has ended."""
    with contextlib.suppress(Exception):  # whatever goes wrong here, the model is unloaded
        hosts = ollama_hosts()
        for _ in range(LAST_REPLY_S):
            if not in_flight(hosts):
                break
            sleep(1)
    return unload_model()


# The model's fit (how many layers each card takes, with LLAMA_ARG_FIT_TARGET left free) is set
# when it loads. When Windows later takes more of the display card (4.9 GB on 2026-12-01, against
# 1.3 GB the day before), the card overfills and generation fell from 7 to 2.4 tokens/s (and to 0.4
# mid-task). Unloading between requests makes the next load fit around what the card has now.
SQUEEZE_MIB = int(os.environ.get("MATES_VRAM_SQUEEZE_MIB", "400"))
WINDOWS_SMI = Path("/mnt/c/Windows/System32/nvidia-smi.exe")


def nvidia_smi(exe=WINDOWS_SMI):
    """The tool that reads the cards. On WSL the Windows one: each run of the Linux one leaves about
    21 objects in the Windows NVIDIA driver until a restart, and 1.4 million of them made Windows
    lag (measured 2026-12-16; the Windows one leaves about none). It can hang: keep the timeouts."""
    return os.environ.get("MATES_NVIDIA_SMI") or (str(exe) if exe.exists() else "nvidia-smi")


NVIDIA_SMI = nvidia_smi()


def display_free_mib(run=subprocess.run):
    """Free MiB on the card with the most memory (the RTX 5070 Ti here, which drives the screens),
    or None when nvidia-smi cannot say."""
    try:
        out = run([NVIDIA_SMI, "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"],
                  capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL).stdout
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
        hosts = ollama_hosts()  # the card comes last: asking it costs the most (nvidia_smi)
        if not hosts or in_flight(hosts, tcp) or not any(http(f"http://{h}/api/ps").get("models") for h in hosts):
            return None
        free = display_free_mib(run)
        if free is None or free >= SQUEEZE_MIB or in_flight(hosts, tcp):  # one may have begun
            return None
        return f"display card down to {free} MiB free: {unload_model(hosts, http)}, so the next load fits around it"
    except Exception:  # best effort, like unload_model
        return None


# A loaded model when Windows runs short (owner yes, 2026-12-17, as long as the shortage is
# sustained and it does not thrash): unloaded between replies once Windows has stayed under
# WINDOWS_FREE_MIN_MB for SHORT_FOR_S, then left alone for HOLD_OFF_S, so a reload is not undone
# again at once. Windows is asked at most once a READ_EVERY_S, only while an idle model is loaded.
SHORT_FOR_S = 300
HOLD_OFF_S = 1800
READ_EVERY_S = 60


def unload_if_windows_short(st, now=None, run=subprocess.run, http=_http, tcp="/proc/net/tcp"):
    """For the one card watcher: `st` is its own dict, kept between calls. Returns a line when it
    unloaded the model, else None. Never raises."""
    now = time.time() if now is None else now
    try:
        if now < st.get("hold_until", 0) or now - st.get("read_at", -READ_EVERY_S) < READ_EVERY_S:
            return None
        if recent_unload(now) is not None:  # the hold-off kept on disk: outlives an exec or a lock
            return None                     # taken over by another watcher
        hosts = ollama_hosts()
        if not hosts or in_flight(hosts, tcp):
            return None
        if not any(http(f"http://{h}/api/ps").get("models") for h in hosts):
            st.pop("since", None)
            return None
        st["read_at"] = now
        free = windows_free_mb(run)
        if free is None or free >= WINDOWS_FREE_MIN_MB:
            st.pop("since", None)
            return None
        since = st.setdefault("since", now)
        if now - since < SHORT_FOR_S or in_flight(hosts, tcp):
            return None
        st.pop("since", None)
        st["hold_until"] = now + HOLD_OFF_S
        return (f"Windows had under {WINDOWS_FREE_MIN_MB} MB free for {round((now - since) / 60)} "
                f"minutes ({free} MB now): {unload_model(hosts, http)}; no second unload for "
                f"{HOLD_OFF_S // 60} minutes")
    except Exception:  # best effort, like refit_if_squeezed
        return None


# The last unload for a Windows shortage, so a refusal soon after can say so (and the log row can
# name the panes in use): one small file for the machine.
UNLOADED = (Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
            / "mates" / "windows-unload.json")
ROOM_FOR_S = 180  # --wait-room: Windows must have had room this long before Qwen loads again
WAIT_ROOM_MAX_S = 1800
WAIT_ROOM_POLL_S = 30


def note_unload(now=None):
    with contextlib.suppress(OSError):
        UNLOADED.parent.mkdir(parents=True, exist_ok=True)
        UNLOADED.write_text(json.dumps({"ts": time.time() if now is None else now}))


def recent_unload(now=None):
    """Minutes since mates unloaded Qwen for a Windows shortage, when under HOLD_OFF_S ago."""
    now = time.time() if now is None else now
    try:
        ago = now - float(json.loads(UNLOADED.read_text())["ts"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return round(ago / 60) if 0 <= ago < HOLD_OFF_S else None


def wait_room(refusal=None, sleep=time.sleep, clock=time.time, tick=None):
    """--wait-room: wait until the machine has had room for Qwen (load_refusal None) for
    ROOM_FOR_S in a row, at most WAIT_ROOM_MAX_S. None once it has, else the last refusal.
    `tick` runs on each look (the caller keeps its pane's idle clock fresh with it)."""
    refusal = refusal or load_refusal
    start, since, reason = clock(), None, None
    while True:
        if tick:
            tick()
        reason = refusal()
        now = clock()
        if reason is None:
            since = now if since is None else since
            if now - since >= ROOM_FOR_S:
                return None
        else:
            since = None
        if now - start >= WAIT_ROOM_MAX_S:
            return reason or "the room did not last long enough"
        sleep(WAIT_ROOM_POLL_S)
