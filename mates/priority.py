"""The owner's order of projects, their shares of the Claude usage, and who uses what now (owner
rule, 2026-12-24: the CEO shares out resources, tokens included, by her priorities).

`mates priority <folder>[=SHARE]...` saves the order, highest first; `mates priority` shows it
beside what each project used of the last day's Claude tokens (priced, so models compare), its CPU
and its open followers. It is for using the quota while she is away: what she asked for is never
held back by it (owner rule, 2026-12-26; ownwork.py tells the two apart). Two rules act on a chat
that does work it chose itself, both on new Claude followers only (panes.follower_slots): a slot is
kept for each working chat that comes first and has no follower open, and a project over its share
starts none while one under its share is working. A chat's own turns are never blocked: the CEO
settles those by message. With no order saved nothing changes."""
import json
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
import session
import usage

DAY_S = 86400
OTHER = "other projects"
USAGE_TAIL = 64 << 20  # bytes of a transcript's end read for one day's usage


def path():
    return Path.home() / ".config" / "mates" / "priorities"


def shares():
    """{project folder: its share of the Claude usage in %, or None}, in the owner's order, highest
    first; {} when none is saved. A line is the folder, then a tab and the share if it has one."""
    try:
        lines = path().read_text().splitlines()
    except OSError:
        return {}
    out = {}
    for x in lines:
        if x.strip() and not x.lstrip().startswith("#"):
            folder, _, share = x.strip().partition("\t")
            out[str(Path(folder).resolve())] = int(share) if share.strip().isdigit() else None
    return out


def order():
    """The project folders in the owner's order, highest first; [] when none is saved."""
    return list(shares())


def _inside(folder, root):
    return Path(folder).resolve().is_relative_to(root)


def kept_for(root, open_repos):
    """The names of the projects a follower slot is kept for while `root` does work it chose itself:
    a chat works there with no follower open (none of `open_repos` is theirs), and it is higher in
    the order or its work is the owner's."""
    projects = order()
    if not projects or not root:
        return []
    mine = _project(root, projects)
    above = projects[:projects.index(mine)] if mine in projects else projects
    first = {}
    for r in chats.live():
        p = _project(r["cwd"], projects)
        at = r["cwd"] if p == OTHER else p
        if r.get("status") != "busy" or _inside(root, at) \
                or any(_inside(o, at) for o in open_repos):
            continue
        if p in above or not ownwork.chosen(r.get("sessionId"), r["cwd"]):
            first[at] = projects.index(p) if p in projects else len(projects)
    return [Path(at).name for at in sorted(first, key=first.get)]


def _working(projects):
    busy = [r["cwd"] for r in chats.live() if r.get("status") == "busy"]
    return [p for p in projects if any(_inside(b, p) for b in busy)]


def _project(folder, projects):
    """The listed project `folder` is in, or OTHER."""
    return next((p for p in projects if _inside(folder, p)), OTHER)


def share_table(now=None):
    """{project: (used %, share % or None)} of the last day's Claude usage below ~/src, for the
    listed projects and for OTHER, which has what the listed shares leave."""
    want = shares()
    cost = usage_by_project(list(want), now)
    total = sum(cost.values()) or 1
    given = [s for s in want.values() if s is not None]
    want[OTHER] = max(0, 100 - sum(given)) if given else None
    return {p: (100 * cost.get(p, 0) / total, s) for p, s in want.items()}


def over_share(table):
    """[(project, used %, share %)] over their share while a listed project under its own is
    working: only then does the overuse take from someone."""
    under = [p for p, (used, s) in table.items() if p != OTHER and s is not None and used < s]
    if not under or not _working(under):
        return []
    return [(p, used, s) for p, (used, s) in table.items() if s is not None and used > s]


def over_on_own_work(now=None):
    """[(project, used %, share %, what)] of over_share whose chat is at work on something it chose
    itself: only that has to make room."""
    projects, own = order(), {}
    for r in chats.live() if any(s is not None for s in shares().values()) else ():
        what = r.get("status") == "busy" and ownwork.chosen(r.get("sessionId"), r["cwd"])
        if what:
            own[_project(r["cwd"], projects)] = what
    return [(p, used, s, own[p]) for p, used, s in over_share(share_table(now)) if p in own] \
        if own else []


def follower_block(root):
    """Why the project of `root` may start no Claude follower for work it chose itself, or None."""
    if not root or not any(s is not None for s in shares().values()):
        return None
    mine = _project(root, order())
    for p, used, share in over_share(share_table()):
        if p == mine:
            name = "the projects not in Wai's order" if p == OTHER else Path(p).name
            return (f"{name} used {used:.0f}% of the last day's Claude usage against a share of "
                    f"{share}%, and a project under its share is working")
    return None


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
    return next((f for f in by_pid.values() if _inside(cwd, f)), None)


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


def _cost(raw, since, seen):
    """What one transcript line cost, in dollars at list price; 0 for one that is no new reply."""
    try:
        d = json.loads(raw)
        msg = d["message"]
        u, mid = msg["usage"], msg["id"]
        at = logrec.epoch(re.sub(r"\.\d+Z$", "Z", d["timestamp"]))
    except (ValueError, KeyError, TypeError):
        return 0
    if at is None or at < since or mid in seen:
        return 0
    seen.add(mid)
    price = leadprice.price_for(msg.get("model")) or leadprice.price_for("claude-opus-5-6")
    def n(key):
        return u.get(key) or 0
    return (n("input_tokens") * price["input"] + n("output_tokens") * price["output"]
            + n("cache_read_input_tokens") * price["cache_read"]
            + n("cache_creation_input_tokens") * price["input"] * 2) / 1e6  # one-hour cache writes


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
                    fh.seek(max(0, size - USAGE_TAIL))
                    total += sum(_cost(raw, since, seen) for raw in fh if b'"usage"' in raw)
            except OSError:
                continue
        out[folder] = out.get(folder, 0) + total
    return out


# --- the command -----------------------------------------------------------------------

def _save(wanted, note):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# Wai's order of projects, highest first, and their shares of the Claude usage in % "
             f"(mates priority), set {time.strftime('%Y-%m-%d')}", f"# {chats._line(note, 300)}",
             *(f if s is None else f"{f}\t{s}" for f, s in wanted.items())]
    tmp = p.with_name(f".{p.name}.{os.getpid()}")
    tmp.write_text("\n".join(lines) + "\n")
    os.replace(tmp, p)


def _show():
    top, recs, want = chats.src(), chats.live(), shares()
    by = {r["cwd"]: r for r in recs}
    rest = [f for f in by if _project(f, want) == OTHER]
    rows = logrec.open_followers(cli.panes._records() or [], since=time.time() - DAY_S)
    cost, cpu = usage_by_project([*want, *rest]), cpu_by_chat(recs)
    total = sum(cost.values()) or 1
    print("Wai's order, highest first:" if want else "No order saved: every project is equal.")
    for i, f in enumerate([*want, *rest], 1):
        if i == len(want) + 1 and want:
            given = [s for s in want.values() if s is not None]
            left = f", {max(0, 100 - sum(given))}% of the usage between them" if given else ""
            print(f"Not in the order (after the ones above{left}):")
        rec = next((r for r in recs if _inside(r["cwd"], f)), None)
        n = sum(1 for r in rows if _inside(r.get("repo") or "/", f))
        share = f" (share {want[f]}%)" if want.get(f) is not None else ""
        state = chats._state(rec, time.time()) + ownwork.shown(rec) if rec else "no chat running"
        print(f"  {f'{i}. ' if i <= len(want) else ''}{os.path.relpath(f, top)}: {state}; "
              f"{100 * cost.get(f, 0) / total:.0f}% of the last day's Claude usage{share}; "
              f"{cpu.get(f, 0):.1f} CPU cores now; {n} followers open")
    other = 100 * cost.get(OTHER, 0) / total
    print(f"  other projects: {other:.0f}% of the last day's Claude usage")
    h, (pressure, _) = usage.read(cwd=str(top)), loadguard._cpu_reading()
    print(f"Claude usage: no reading ({h['why']})" if "why" in h else
          f"Claude usage: {h['used']:.0f}% of the week's, the pace line is at {h['allowed']:.0f}%; "
          f"{h['five_hour']:.0f}% of the 5-hour window's")
    print(f"Machine: {os.cpu_count()} cores ({cpu.get(None, 0):.1f} not traced to a chat), "
          f"CPU pressure {'unknown' if pressure is None else f'{pressure:.0f}%'}, "
          f"{(loadguard._mem_available_mb() or 0) / 1024:.0f} GB of RAM available")


def _wanted(words):
    """{folder: share or None} from `folder` and `folder=SHARE` words, in their order."""
    out = {}
    for word in words:
        name, eq, share = word.rpartition("=")
        if not eq:
            name, share = word, ""
        if eq and not (share.isdigit() and 1 <= int(share) <= 100):
            cli.die(f"{word!r}: a share is a whole number from 1 to 100 (% of the Claude usage)")
        out[str(chats._resolve(name))] = int(share) if eq else None
    if sum(s or 0 for s in out.values()) > 100:
        cli.die("the shares add up to more than 100%")
    return out


def priority(args):
    """Show who uses what in the owner's order, or save a new order."""
    p = cli._parser("priority",
                    'mates priority [<folder>[=SHARE]... --note "<Wai\'s words>" | --clear]')
    p.add_argument("folders", nargs="*")
    p.add_argument("--note")
    p.add_argument("--clear", action="store_true")
    a = p.parse_args(args)
    if not a.folders and not a.clear:
        _show()
        return 0
    if os.environ.get("CLAUDECODE") == "1" and os.environ.get("MATES_CEO") != "1":
        cli.die("only the CEO chat (in ~/src) or Wai's own shell sets the order")
    if a.clear:
        path().unlink(missing_ok=True)
        print("mates: the order is cleared; every project is equal")
        return 0
    if not a.note:
        cli.die('a new order needs --note "<the words of Wai it comes from>"')
    wanted = _wanted(a.folders)
    _save(wanted, a.note)
    print("mates: saved, highest first: " + ", ".join(
        Path(f).name + ("" if s is None else f" {s}%") for f, s in wanted.items()))
    return 0
