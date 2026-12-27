"""`mates priority`: who goes first (pie.py), beside what each project used of the last day's Claude
tokens (priced, so models compare), its CPU and its open followers (owner rule, 2026-12-24: the CEO
shares out resources, tokens included, by her priorities).

`--ladder`, `--pie` and `--asked-only` save a new set, all of it at once. What acts on it: the
follower slots (panes.follower_slots), new Qwen tasks (roomguard.load_guard), `mates own` and the
CEO's watch. A chat's own turns are never blocked: the CEO settles those by message."""
import os
import re
import time
from pathlib import Path

import chats
import cli
import leadprice
import loadguard
import logrec
import ownwork
import pie
import session
import usage

DAY_S = pie.DAY_S
OTHER = "other projects"


# --- who uses what -------------------------------------------------------------------

def _stats():
    """{pid: (parent pid, CPU ticks used)} of every process."""
    out = {}
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                f = (d / "stat").read_text().rsplit(")", 1)[1].split()
                out[int(d.name)] = (int(f[1]), int(f[11]) + int(f[12]))
            except (OSError, ValueError, IndexError):
                continue
    return out


def _session_of(pid):
    """The Claude session that started a process, from its environment, or None."""
    try:
        env = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return None
    m = re.search(rb"(?:^|\0)CLAUDE_CODE_SESSION_ID=([0-9a-f-]{36})(?:\0|$)", env)
    return m.group(1).decode() if m else None


def _owner(pid, stats, by_pid, by_session):
    """The folder of the chat a process belongs to: the claude above it, else (a job that outlived
    a restart) the session named in its or a parent's environment, else the chat whose folder it
    runs in."""
    p = pid
    while p in stats and p > 1:
        folder = by_pid.get(p) or by_session.get(_session_of(p))
        if folder:
            return folder
        p = stats[p][0]
    try:
        cwd = os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return None
    return next((f for f in by_pid.values() if pie.inside(cwd, f)), None)


def cpu_by_chat(recs, seconds=1.0):
    """{folder: cores in use} over `seconds` for the chats in `recs`; what belongs to none of them
    (containers, the desktop's own work) is under None."""
    by_pid = {r["pid"]: r["cwd"] for r in recs}
    by_session = {r.get("sessionId"): r["cwd"] for r in recs}
    first, t0 = _stats(), time.monotonic()
    time.sleep(seconds)
    second, took, out = _stats(), time.monotonic() - t0, {}
    for pid, (_, ticks) in second.items():
        used = ticks - first.get(pid, (0, 0))[1]
        if used > 0:
            folder = _owner(pid, second, by_pid, by_session)
            out[folder] = out.get(folder, 0) + used / os.sysconf("SC_CLK_TCK") / took
    return out


def usage_by_project(projects, now=None):
    """{project: dollars at list price over the last day} for every chat below ~/src, subagents and
    worktrees included; what belongs to none of `projects` is under OTHER."""
    since, out = (now or time.time()) - DAY_S, {}
    keys = sorted(((session.repo_key(p), p) for p in projects), key=lambda kp: -len(kp[0]))
    for d in session.PROJECTS_DIR.glob(session.repo_key(chats.src()) + "-*"):
        folder = next((p for k, p in keys if d.name == k or d.name.startswith(k + "-")), OTHER)
        total, seen = 0, set()
        for f in d.rglob("*.jsonl"):
            try:
                size = f.stat().st_size
                if f.stat().st_mtime < since:
                    continue
                with open(f, "rb") as fh:
                    fh.seek(max(0, size - pie.USAGE_TAIL))
                    total += sum(leadprice.line_cost(raw, seen, since) for raw in fh
                                 if b'"usage"' in raw)
            except OSError:
                continue
        out[folder] = out.get(folder, 0) + total
    return out


# --- the command -----------------------------------------------------------------------

def _save(p, note):
    f = pie.path()
    f.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Who goes first when Wai did not ask (mates priority), set "
             + time.strftime("%Y-%m-%d"), f"# {chats._line(note, 300)}",
             *(f"ladder\t{s.folder}\t{s.kind}" for s in p.ladder),
             *(f"pie\t{s.folder}\t{s.kind}\t{n}" for s, n in p.pie.items()),
             *(f"asked\t{x}" for x in p.asked)]
    tmp = f.with_name(f".{f.name}.{os.getpid()}")
    tmp.write_text("\n".join(lines) + "\n")
    os.replace(tmp, f)


def _steps(p, table=None, working=()):
    """The lines that say who goes first; with a `table` (pie.standing) also what was used."""
    def now(s):
        at = [f"{r.get('name')}: {chats._line(work['event'] or work['what'], ownwork.WHAT_MAX)}"
              for r, work, mine, _ in working if mine == s]
        return f"; now {'; '.join(at)}" if at else ""
    out = ["1. what Wai asks for, in any project"]
    empty = "; empty" if table is not None else ""
    out += [f"{i}. {pie.label(s)}, once something outside the chats calls for it{now(s) or empty}"
            for i, s in enumerate(p.ladder, 2)]
    total = sum(p.pie.values())
    if p.pie:
        closed = pie.line() if table is not None else None
        out.append(f"{len(out) + 1}. the pie, for what is left while usage is under the pace line"
                   + (f" (closed: {closed})" if closed else "") + ":")
    for s in pie.by_turn(table) if table else p.pie:
        used = f", used {table[s][0]:.0f}% of the pie's last day" if table else ""
        out.append(f"   {pie.label(s)} {100 * p.pie[s] / total:.0f}%{used}{now(s)}")
    if p.asked:
        out.append("Only what Wai asks for: " + ", ".join(pie.name(f) for f in p.asked))
    return out


def _show():
    recs, p, working = chats.live(), pie.plan(), pie.at_work()
    listed = list(dict.fromkeys([*(s.folder for s in p.slices), *p.asked]))
    rest = [r["cwd"] for r in recs if pie.project(r["cwd"], listed) not in listed]
    if p.slices:
        print("\n".join(_steps(p, pie.standing(), working)))
        if rest:
            print("Not placed, so the same until Wai says: " + ", ".join(pie.name(f) for f in rest))
    else:
        print("Nothing saved: what Wai asks for goes first, and the rest is equal.")
    rows = logrec.open_followers(cli.panes._records() or [], since=time.time() - DAY_S)
    folders = [*listed, *rest]
    cost, cpu = usage_by_project(folders), cpu_by_chat(recs)
    total = sum(cost.values()) or 1
    print("\nWho uses what (her requests included):")
    for f in sorted(folders, key=lambda f: -cost.get(f, 0)):
        rec = next((r for r in recs if pie.project(r["cwd"], folders) == f), None)
        n = sum(1 for r in rows if pie.project(r.get("repo") or "/", folders) == f)
        state = chats._state(rec, time.time()) + ownwork.shown(rec) if rec else "no chat running"
        print(f"  {pie.name(f)}: {state}; {100 * cost.get(f, 0) / total:.0f}% of the last day's "
              f"Claude usage; {cpu.get(rec and rec['cwd'], 0) if rec else 0:.1f} CPU cores now; "
              f"{n} followers open")
    other = 100 * cost.get(OTHER, 0) / total
    print(f"  other projects: {other:.0f}% of the last day's Claude usage")
    h, (pressure, _) = usage.read(uncap=False), loadguard._cpu_reading()
    print(f"Claude usage: no reading ({h['why']})" if "why" in h else
          f"Claude usage: {h['used']:.0f}% of the week's, the pace line is at {h['allowed']:.0f}%; "
          f"{h['five_hour']:.0f}% of the 5-hour window's")
    print(f"Machine: {os.cpu_count()} cores ({cpu.get(None, 0):.1f} not traced to a chat), "
          f"CPU pressure {'unknown' if pressure is None else f'{pressure:.0f}%'}, "
          f"{(loadguard._mem_available_mb() or 0) / 1024:.0f} GB of RAM available")


def _slice(word):
    """The Slice that `APP:tickets` (its short name), `my-app:tickets` or `my-app` names."""
    name, _, kind = word.partition(":")
    if kind and not pie.KIND.fullmatch(kind):
        cli.die(f"{word!r}: a kind of work is one lower-case word, such as {name}:tickets")
    return pie.Slice(str(chats._resolve(pie.keys().get(name.upper(), name))), kind)


def _wanted(ladder, slices, asked):
    """The Plan the words of the command stand for; it exits on one that is unclear."""
    pie_ = {}
    for word in slices:
        what, eq, weight = word.rpartition("=")
        if not eq or not weight.isdigit() or not 1 <= int(weight) <= 100:
            cli.die(f"{word!r}: a slice of the pie is NAME=WEIGHT, a whole number from 1 to 100")
        pie_[_slice(what)] = int(weight)
    p = pie.Plan(tuple(_slice(x) for x in ladder), pie_, tuple(_slice(x).folder for x in asked))
    if len({*p.slices}) < len(ladder) + len(slices) or {*p.asked} & {s.folder for s in p.slices}:
        cli.die("each kind of work goes in one place, once")
    folders = [s.folder for s in p.slices]
    if any(not s.kind and folders.count(s.folder) > 1 for s in p.slices):
        cli.die("a project with several kinds of work needs a name for each, such as APP:tickets")
    return p


def priority(args):
    """Show who goes first and who uses what, or save a new ladder and pie."""
    ap = cli._parser("priority", "mates priority [--ladder NAME:KIND... --pie NAME[:KIND]=N... "
                    '--asked-only NAME... --note "<Wai\'s words>" | --clear]')
    for flag in ("--ladder", "--pie", "--asked-only"):
        ap.add_argument(flag, nargs="+", default=[])
    ap.add_argument("--note")
    ap.add_argument("--clear", action="store_true")
    a = ap.parse_args(args)
    if not (a.ladder or a.pie or a.asked_only or a.clear):
        _show()
        return 0
    if os.environ.get("CLAUDECODE") == "1" and os.environ.get("MATES_CEO") != "1":
        cli.die("only the CEO chat (in ~/src) or Wai's own shell sets who goes first")
    if a.clear:
        pie.path().unlink(missing_ok=True)
        print("mates: cleared; what Wai asks for goes first, and the rest is equal")
        return 0
    if not a.note:
        cli.die('this needs --note "<the words of Wai it comes from>"')
    if not a.pie:
        cli.die("give the whole set at once: --pie, and --ladder and --asked-only if there are any")
    p = _wanted(a.ladder, a.pie, a.asked_only)
    _save(p, a.note)
    print("mates: saved. Who goes first:\n" + "\n".join(_steps(p)))
    return 0
