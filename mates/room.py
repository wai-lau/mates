"""Whether there is room for work from the pie (owner rules: 2026-12-26, keep the hardware as active
as possible, with the right priorities; 2026-12-31, keep the usage up with the followers' pace).

`mates watch` asks every 10 minutes and wakes The Envoy, who hands the work out. It says nothing
past the pace line, or when every chat with a slice is on what she asked for. While she types in
any chat, only that no chat is on the pie is news: the rest of the machine is hers. It never names
a step of the ladder: only something outside the chats fills one."""
import json

import chats
import loadguard
import ownwork
import pie
import session

AWAY_S = 30 * 60      # she is away once she has typed in no chat for this long
CPU_IDLE = 50.0       # % of the cores in use, on average since the last look: under it, room
CARD_IDLE = 10        # % the display card is in use
LOOK_S = (60, 3600)   # the CPU's average is over a time between these


def _typed_since(sid, since):
    """Whether Wai typed in chat `sid` after `since`. Read backwards, as far as that time."""
    talk, size = chats.transcript(sid), 1 << 20
    if talk is None or talk.stat().st_mtime < since:
        return False
    with open(talk, "rb") as f:
        end = f.seek(0, 2)
        while size <= ownwork.MAX_READ:
            f.seek(max(0, end - size))
            lines = f.read(min(size, end)).splitlines()[0 if size >= end else 1:]
            if any(ownwork.typed(raw) and (ownwork.when(raw) or 0) >= since for raw in lines):
                return True
            first = next(filter(None, map(ownwork.when, lines)), None)
            if size >= end or (first is not None and first < since):
                return False
            size *= 4
    return True  # too much was written since to say: she may be there


def away(now):
    """Whether Wai has typed in no chat for AWAY_S. A private folder's chat is not read."""
    return not any(_typed_since(r.get("sessionId"), now - AWAY_S) for r in chats.running()
                   if not chats.private(r["cwd"]))


def cpu_used(now):
    """% of the cores in use since the last call, or None when that is too short or long ago."""
    last_f = session.STATE_DIR.parent / "ceo-cpu.json"
    try:
        n = [int(x) for x in (loadguard.PROC / "stat").read_text().split("\n", 1)[0].split()[1:9]]
    except OSError:
        return None
    total, idle = sum(n), n[3] + n[4]  # idle, and idle while a disk is read
    last = chats._read_json(last_f)
    ago = now - last.get("at", 0)
    if 0 <= ago < LOOK_S[0]:
        return None
    session.STATE_DIR.parent.mkdir(parents=True, exist_ok=True)
    last_f.write_text(json.dumps({"at": now, "total": total, "idle": idle}))
    if ago > LOOK_S[1] or total <= last["total"]:  # long ago, or the machine has restarted
        return None
    return 100 - 100 * (idle - last["idle"]) / (total - last["total"])


def idle(cpu):
    """What of the machine sits idle, in words: the CPU (`cpu` % in use), the display card."""
    out = [f"the CPU ({cpu:.0f}% in use)"] if cpu is not None and cpu < CPU_IDLE else []
    busy, free = loadguard.display_busy_pct(), loadguard.display_free_mib()
    if busy is not None and busy <= CARD_IDLE and (free or 0) >= loadguard.VRAM_NEED_MIB:
        out.append(f"the display card ({busy}% in use, {free / 1024:.0f} GB free)")
    return out


def news(now, told=()):
    """{"room" or "idle": the line for The Envoy}: no chat is on work from the pie, or some is and
    the machine has more to give. A key in `told` is not looked for."""
    cpu, p = cpu_used(now), pie.plan()  # first, so that the next call has an average
    if not p.pie or pie.line():
        return {}
    at_work = pie.at_work()
    own = [chats._line(str(r.get("name")), 60) for r, work, _, stop in at_work if work and not stop]
    key = "idle" if own else "room"
    hers = {pie.home(r["cwd"], p) for r, work, _, _ in at_work
            if not work and r.get("status") == "busy"}  # one with only a job running can take more
    turn = [pie.label(s) for s in pie.by_turn(pie.standing(now=now)) if s.folder not in hers]
    if key in told or not turn or (own and not away(now)):
        return {}
    free = idle(cpu)
    if own and not free:
        return {}
    ram = loadguard._mem_available_mb() / 1024
    machine = f"{' and '.join(free) or 'nothing much'} idle, {ram:.0f} GB of RAM available"
    what = (f"The machine has more to give while {', '.join(own)} does work of its own" if own else
            "There is room for work from the pie and no chat is on any")
    return {key: f"{what}: {machine}. Whose turn it is: {', then '.join(turn[:3])}. Cloud boxes: "
                 "`mates cloud` says how many are left"}
