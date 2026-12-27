"""The background jobs of a chat, from /proc, for `mates watch`: a wait loop whose end never comes
runs on for hours after its job is done, and the chat only looks as if something were running (the
retro for 2026-12-26: 2.5 hours). Reads names and times of processes, no file of the chat."""
import os

import loadguard

SNAPSHOT = b"/.claude/shell-snapshots/"  # in the command line of each shell Claude Code starts
WAITS = {"sh", "bash", "zsh", "dash", "sleep"}
LOOP_S = 30 * 60   # a loop has to have run this long
FIRST_S = 60       # a sleep begun later than this after its job is not the first: a loop, no timer
WORK = 0.01        # the share of one core, since its start, from which a process is at work
HZ = os.sysconf("SC_CLK_TCK")


def _procs():
    """{pid: (parent, name, start in s after boot, CPU s used, its ended children included)}."""
    out = {}
    for d in loadguard.PROC.iterdir():
        if not d.name.isdigit():
            continue
        try:
            head, rest = (d / "stat").read_text().rsplit(")", 1)
            f = rest.split()
            out[int(d.name)] = (int(f[1]), head.split("(", 1)[1], int(f[19]) / HZ,
                                sum(map(int, f[11:15])) / HZ)
        except (OSError, ValueError, IndexError):
            continue
    return out


def _read(pid, name):
    try:
        return (loadguard.PROC / str(pid) / name).read_bytes()
    except OSError:  # it has ended, or is another user's
        return b""


def _above(pid, procs):
    """The processes above `pid`, nearest first."""
    out = []
    while (pid := procs.get(pid, (0,))[0]) in procs and pid not in out:
        out.append(pid)
    return out


def wait_loop(chat, sid):
    """{"pid", "s"} of the longest background job of the chat (its claude's pid, its session
    id) when each of its jobs is only shells and a sleep that comes round again, for over LOOP_S,
    and no process it started is at work. Else None. Jobs that outlived a restart of the chat count
    by the session id in their environment."""
    procs = _procs()
    up = float((loadguard.PROC / "uptime").read_text().split()[0])
    mine = f"CLAUDE_CODE_SESSION_ID={sid}".encode()
    above = {p: _above(p, procs) for p in procs}
    started = [p for p in procs if p != chat and
               (chat in above[p] or mine in _read(p, "environ").split(b"\0"))]
    shells = {p for p in started if SNAPSHOT in _read(p, "cmdline")}
    jobs = {p for p in shells if not shells & set(above[p])}
    for p in started:
        _, name, start, cpu = procs[p]
        if jobs & {p, *above[p]}:
            if name not in WAITS:
                return None
        elif chat not in above[p] and cpu > WORK * (up - start):
            return None  # it runs apart from its job's shell: what the loop waits for
    for j in jobs:
        _, _, start, cpu = procs[j]
        again = any(procs[p][1] == "sleep" and procs[p][2] - start > FIRST_S
                    for p in started if j in above[p])
        if up - start < LOOP_S or cpu > WORK * (up - start) or not again:
            return None
    return max(({"pid": j, "s": int(up - procs[j][2])} for j in jobs),
               key=lambda x: x["s"], default=None)
