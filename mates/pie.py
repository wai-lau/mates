"""What goes first when it was not Wai who asked: a strict ladder, then a pie (owner rules,
2026-12-26). `mates priority` saves and shows them.

1. What Wai asks for, in any project: all work that its chat has not declared its own (ownwork.py).
2. The ladder: steps for people who use the products now, a higher one always first. A step is empty
   until something outside the chats fills it (a log line, an alert, a user's report), so the claim
   names that event. The pace line does not hold it back.
3. The pie: slices, by weight, of what is left for work a chat thought of itself. It goes on only
   while usage is under the followers' pace line. A share only settles who goes first when two want
   the same room, and never leaves room unused (owner rule, 2026-12-28): a slice may go over it
   while no other one waits.

A project in neither does only what Wai asks for. A share is counted on what the slices themselves
used of the last day's Claude tokens (at list price, so models compare): her requests and the ladder
cost a project nothing here. With nothing saved, only the pace line holds."""
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import chats
import cli
import leadprice
import ownwork
import usage

DAY_S = 86400
STEP_S = 4 * 3600         # an event fills a step of the ladder this long, then it is named again
USAGE_TAIL = 64 << 20     # bytes of a transcript's end read for one day's usage
KIND = re.compile(r"[a-z][a-z0-9-]{0,30}")


class Slice(NamedTuple):
    """A kind of work in one project; the kind is "" where the project has one kind only."""
    folder: str
    kind: str = ""


@dataclass(frozen=True)
class Plan:
    ladder: tuple = ()                        # Slices, the first one first
    pie: dict = field(default_factory=dict)   # {Slice: weight}
    asked: tuple = ()                         # folders with only what Wai asks for

    @property
    def slices(self):
        return [*self.ladder, *self.pie]


def path():
    return Path.home() / ".config" / "mates" / "priorities"


def plan():
    """The saved Plan. A line is `ladder`, `pie` or `asked`, the folder, the kind and the weight,
    with tabs between; one that cannot be read is left out."""
    ladder, pie, asked = [], {}, []
    try:
        lines = path().read_text().splitlines()
    except OSError:
        lines = []
    for x in lines:
        what, folder, kind, weight = [*x.split("\t"), "", "", ""][:4]
        if what == "ladder" and folder:
            ladder.append(Slice(folder, kind))
        elif what == "pie" and folder and weight.isdigit() and int(weight):
            pie[Slice(folder, kind)] = int(weight)
        elif what == "asked" and folder:
            asked.append(folder)
    return Plan(tuple(ladder), pie, tuple(asked))


def keys():
    """{the short name of a project, as in SOX-2, old ones too: its folder} (~/.claude/issue.py)."""
    out = {}
    try:
        for key, v in json.loads((Path.home() / ".claude" / "issue-keys.json").read_text()).items():
            out |= dict.fromkeys(v.get("was") or [], v["dir"]) | {key: v["dir"]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return out


def name(folder):
    """The short name of a project where it has one, else its folder's."""
    # old keys come before the new one of their folder, which wins
    new = {str(Path(d).resolve()): k for k, d in keys().items()}
    return new.get(folder) or Path(folder).name


def label(s):
    return f"{name(s.folder)}:{s.kind}" if s.kind else name(s.folder)


def inside(folder, root):
    return Path(folder).resolve().is_relative_to(root)


def project(folder, folders):
    """The one of `folders` that `folder` is in, the deepest, as projects lie in one another; else
    itself."""
    own = str(Path(folder).resolve())
    return max((f for f in folders if inside(folder, f)), key=len, default=own)


def home(folder, p):
    """The project of the plan that `folder` is in, else the folder itself."""
    return project(folder, [s.folder for s in p.slices] + list(p.asked))


# --- what one chat's own work is, and whether it may go on ----------------------------------

def line():
    """Why the pie is closed now, or None while usage is under the followers' pace line."""
    h = usage.read()
    return None if h.get("on") else (
        f"no work of a chat's own while Claude followers are off ({usage.closed_why(h)})")


def pick(folder, p, kind=None, event=None):
    """(Slice, None) for work a chat in `folder` chose, or (None, why it has no place). With an
    event it is a step of the ladder, else a slice of the pie."""
    at = home(folder, p)
    mine = [s for s in (p.ladder if event else p.pie) if s.folder == at]
    if kind:
        mine = [s for s in mine if kind in (s.kind, label(s))]
    if len(mine) == 1:
        return mine[0], None
    if mine:
        return None, "say which it is: --slice " + " or --slice ".join(s.kind for s in mine)
    if at in p.asked:
        return None, f"in {name(at)} Wai wants only what she asks for"
    where = "step on the ladder" if event else "slice of the pie"
    return None, f"{name(at)} has no {where}" + (f" called {kind}" if kind else "")


def place(work, folder, now=None):
    """(the Slice of `work` (ownwork.chosen) or None, why it may not go on now or None)."""
    p = plan()
    if not p.slices:
        return None, line()
    s, why = pick(folder, p, work.get("kind"), work.get("event"))
    if s is None:
        return None, why
    if s not in p.ladder:
        return s, line()
    if (now or time.time()) - work["since"] > STEP_S:
        return s, (f"its event was named over {STEP_S // 3600} hours ago; if that still goes on, "
                   "name what you see of it now")
    return s, None


def at_work(states=("busy", "shell")):
    """[(chat, its own work or None, that work's Slice, why it may not go on)] of the running chats
    in one of `states`: `shell` is a chat whose turn has ended and whose background job runs."""
    out = []
    for r in chats.live():
        if r.get("status") in states:
            work = ownwork.chosen(r.get("sessionId"), r["cwd"])
            out.append((r, work, *(place(work, r["cwd"]) if work else (None, None))))
    return out


# --- who comes first ------------------------------------------------------------------------

def spent(now=None):
    """{Slice: dollars at list price of the last day} of what the chats chose themselves, their
    subagents included."""
    since, out, seen = (now or time.time()) - DAY_S, {}, set()
    for sid, folder, kind, start, end in ownwork.spans(since):
        talk = chats.transcript(sid)
        if talk is None:
            continue
        for f in (talk, *talk.with_suffix("").rglob("*.jsonl")):
            try:
                st = f.stat()
                if st.st_mtime < max(since, start):
                    continue
                with open(f, "rb") as fh:
                    fh.seek(max(0, st.st_size - USAGE_TAIL))
                    cost = sum(leadprice.line_cost(raw, seen, max(since, start), end)
                               for raw in fh if b'"usage"' in raw)
            except OSError:
                continue
            out[Slice(folder, kind)] = out.get(Slice(folder, kind), 0) + cost
    return out


def standing(among=None, now=None):
    """{Slice: (used %, share %)} of the pie, or as if only the slices `among` had work."""
    pie = {s: n for s, n in plan().pie.items() if among is None or s in among}
    cost = spent(now)
    total, weights = sum(cost.get(s, 0) for s in pie) or 1, sum(pie.values())
    return {s: (100 * cost.get(s, 0) / total, 100 * n / weights) for s, n in pie.items()}


def by_turn(table):
    """The slices of a `standing`, the one furthest under its share first."""
    return sorted(table, key=lambda s: table[s][0] - table[s][1])


def kept_for(root, mine, open_repos):
    """The names of the projects a follower slot is kept for while `root` does work of its own in
    slice `mine`: a chat is in a turn there and has no follower open (none of `open_repos` is
    theirs), on Wai's work or a step of the ladder before mine; or it is on a slice further under
    its share and has asked for a follower that it did not get yet. That a chat of the pie is at
    work does not say that it has work for one: on 2026-12-28 a slice was refused followers for
    another one that only waited for a background job."""
    p, first = plan(), {}
    mine_at, taken = home(root, p), {home(o, p) for o in open_repos}
    chatting = [(at, work, s) for r, work, s, stop in at_work(("busy",))
                if not stop and (at := home(r["cwd"], p)) != mine_at
                and (ownwork.asked(r.get("sessionId")) if s in p.pie else at not in taken)]
    slices = {s for _, _, s in chatting if s in p.pie}
    turn = by_turn(standing({mine, *slices})) if mine in p.pie and slices else []
    order = [*p.ladder, *turn]
    ahead = order[:order.index(mine)] if mine in order else order
    for at, work, s in chatting:
        if work is None or s in ahead:
            first[at] = min(first.get(at, len(order)), -1 if work is None else ahead.index(s))
    return [name(at) for at in sorted(first, key=first.get)]


def _qwen_at():
    """The repos where Qwen is on a task now: one that it has neither finished nor asked about."""
    return [root for root, q in cli._open_tasks()
            if not any((Path(q["worktree"]) / ".mates" / f).exists() for f in cli.PROTOCOL)]


def refusal(root):
    """Why Qwen gets no new task from the chat of `root` now, or None: its own work may not go on,
    or the one model is at a task of another slice, further under its share, and would slow down."""
    work = ownwork.mine(root)
    if not work:
        return None
    mine, stop = place(work, root)
    why, p = stop, plan()
    if not stop and mine in p.pie:
        there = {home(r, p) for r in _qwen_at()}
        table = standing({mine, *(s for _, _, s, halt in at_work()
                                  if s in p.pie and s.folder in there and not halt)})
        (used, share), first = table[mine], by_turn(table)[0]
        if first != mine and used > share:
            why = (f"{label(mine)} used {used:.0f}% of what it and the slices with a Qwen task did "
                   f"in the last day, its share is {share:.0f}%; {label(first)} comes first")
    return why and f"this chat chose its work itself ({work['what']}): {why}"
