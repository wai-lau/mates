"""What a chat works on: something the owner asked for, or work it chose itself.

What she asks for comes first, whatever its project (owner rule, 2026-12-26); the ladder and the pie
(pie.py) are for the rest. No record says when her request is done and a chat goes on to an idea of
its own, so the chat says it: `mates own "<what>"`, with `--event` for trouble that reaches people
who use the product now. Until then its work counts as hers. It counts as hers again when she types
in that chat, when The Envoy passes on her words (with the command that checks them), or at `mates
own --done`. The times are kept, so that a slice's share counts only what the slice itself used."""
import contextlib
import json
import os
import re
import time
from pathlib import Path

import chats
import cli
import logrec

MAX_READ = 64 << 20  # more than this in the transcript since the last look: unknown, so hers
KEEP_S = 30 * 86400
WHAT_MAX = 120
EVENT_MIN = 12    # characters: a word such as "crash" says nothing that can be checked
GOES_ON = "Your own work goes on."  # as ceo.md has it
ASKED_S = 20 * 60  # as ceo.md and lead.md have it; half of 197 followers were done in 19 minutes
SPANS = "spans.list"
SPANS_S = 3 * 86400


def folder():
    return Path(cli.LOG).parent / "own-work"


def save(sid, what, home="", kind="", event=""):
    """Chat `sid` turns to work it chose itself; only what comes in from now on can end that."""
    d, talk = folder(), chats.transcript(sid)
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob("*.json"):
        if old.stat().st_mtime < time.time() - KEEP_S:
            old.unlink(missing_ok=True)
    done(sid)
    _write(d / f"{sid}.json", {"what": what, "at": talk.stat().st_size if talk else 0,
                               "since": time.time(), "folder": home, "kind": kind,
                               "event": event})


def done(sid, at=None):
    """Chat `sid` no longer does work of its own, since `at`: the time it did is kept."""
    path = folder() / f"{sid}.json"
    try:
        st = json.loads(path.read_text())
        row = [sid, st["folder"], st["kind"], st["since"], at or time.time()]
        old = [r for r in _rows() if r[4] > time.time() - SPANS_S]
        _write(folder() / SPANS, [*old, row])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)
    asks(sid, False)


def asks(sid, wants=True):
    """Chat `sid` asks for a follower for its own work, or (`wants` False) has it now."""
    f = folder() / f"{sid}.ask"
    with contextlib.suppress(OSError):
        if wants:
            f.touch()
        else:
            f.unlink(missing_ok=True)


def asked(sid, now=None):
    """Whether chat `sid` asked for a follower in the last ASKED_S and has not started one since."""
    with contextlib.suppress(OSError):
        return (now or time.time()) - (folder() / f"{sid}.ask").stat().st_mtime < ASKED_S
    return False


def _rows():
    try:
        return [r for r in json.loads((folder() / SPANS).read_text()) if len(r) == 5]
    except (OSError, ValueError, TypeError):
        return []


def spans(since):
    """[(session, folder, kind, start, end)] of the times chats did work of their own after
    `since`, those still at it included."""
    now, open_ = time.time(), []
    for f in sorted(folder().glob("*-*.json")):
        st = chosen(f.stem, None)
        if st:
            open_.append((f.stem, st["folder"], st["kind"], st["since"], now))
    return [tuple(r) for r in _rows() if r[4] > since] + open_


def _write(path, st):
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, path)


def _message(raw):
    """({kind, name, ...} of who sent it, the text) of a transcript line with a message to the chat,
    else ({}, "")."""
    if b'"origin"' not in raw:
        return {}, ""
    try:
        d = json.loads(raw)
        att = d.get("attachment") or {}
        origin = d.get("origin") or att.get("origin") or {}
        said = att.get("prompt") if att else (d.get("message") or {}).get("content")
        if isinstance(said, list):
            said = "\n".join(p.get("text") or "" for p in said)
        return dict(origin), str(said)
    except (ValueError, AttributeError, TypeError):
        return {}, ""


def typed(raw):
    """Whether this transcript line is a message the owner typed. mates types too ("[mates retro]
    ...")."""
    origin, said = _message(raw)
    return origin.get("kind") == "human" and not said.lstrip().startswith("[mates")


def _from_her(raw):
    """Whether she typed it in the chat, or it is The Envoy's with her words in it: The Envoy also
    writes for itself, and says GOES_ON when her words are a rule or a yes and no new work."""
    origin, said = _message(raw)
    return typed(raw) or (origin.get("kind") == "peer" and origin.get("name") in chats.CEO
                          and "wai_said.py" in said and GOES_ON not in said)


def when(raw):
    """When a transcript line was written, or None."""
    with contextlib.suppress(ValueError, KeyError, TypeError):
        return logrec.epoch(re.sub(r"\.\d+Z$", "Z", json.loads(raw)["timestamp"]))
    return None


def chosen(sid, cwd):
    """{what, folder, kind, event, since} of what chat `sid` in folder `cwd` chose to work on
    itself, or None: its work is the owner's, or nothing says otherwise. A private folder's
    transcript is not read: its work is hers."""
    path = folder() / f"{sid}.json"
    if not sid or not path.exists():
        return None
    try:
        st = json.loads(path.read_text())
        if chats.private(cwd or st.get("folder") or "/"):
            return None
        talk = chats.transcript(sid)
        st = {"folder": str(cwd or ""), "kind": "", "event": "", "since": time.time(), **st}
        st["what"], at, end = str(st["what"]), int(st["at"]), None
        with open(talk, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            if at <= size <= at + MAX_READ:
                f.seek(at)
                new = f.read(size - at)
                new = new[:new.rfind(b"\n") + 1]
                hers = next((raw for raw in new.splitlines() if _from_her(raw)), None)
                if hers is None:
                    if new:
                        _write(path, {**st, "at": at + len(new)})
                    return st
                end = when(hers)
        done(sid, end)
    except (OSError, ValueError, KeyError, TypeError):
        pass  # unreadable: hers
    return None


def mine(root):
    """`chosen` for the chat this command runs in."""
    return chosen(os.environ.get("CLAUDE_CODE_SESSION_ID"), root) if root else None


def shown(rec):
    """What the overviews add to a chat's state: what it chose itself, for which slice, and the
    event it names for a step of the ladder."""
    import pie  # lazy: it imports this module
    work = chosen(rec.get("sessionId"), rec["cwd"])
    if not work:
        return ""
    s, stop = pie.place(work, rec["cwd"])
    event = f"; its event: {chats._line(work['event'], WHAT_MAX)}" if work["event"] else ""
    halt = f"; TO STOP: {stop}" if stop else ""
    return (f", on work it chose itself{f' ({pie.label(s)})' if s else ''}: "
            f"{chats._line(work['what'], WHAT_MAX)}{event}{halt}")


def _state(sid, root):
    """`mates own` alone: what this chat chose itself, and whether such work may go on or start."""
    import pie
    import usage
    work = chosen(sid, root)
    _, stop = pie.place(work or {}, root)
    if work:
        print(f"mates: this chat works on something it chose itself: {work['what']}. "
              + (f"It may not go on now: {stop}" if stop else "It may go on"))
    else:
        print("mates: this chat's work counts as what Wai asked for. Work of its own "
              + (f"may not start now: {stop}" if stop else
                 'may start: mates own "<what>" first'))
    print(usage.report(usage.read()))
    return 0


def own(args):
    """Say that this chat now works on something it chose itself, or no longer does."""
    import pie
    p = cli._parser("own", 'mates own "<what>" [--event "<log line, alert or report>"] '
                    "[--slice KIND] | --done (alone: how it stands)")
    p.add_argument("what", nargs="?")
    p.add_argument("--event", help="what happened outside the chats that people who use the "
                   "product feel now: it makes this a step of the ladder")
    p.add_argument("--slice", help="which kind of work, where the project has several")
    p.add_argument("--done", action="store_true")
    a = p.parse_args(args)
    sid, root = os.environ.get("CLAUDE_CODE_SESSION_ID"), cli._lead_root()
    alone = not a.done and a.what is None and not (a.event or a.slice)
    if not alone and a.done == bool((a.what or "").strip()):
        cli.die('say what you chose to work on: mates own "<what>", or --done when that is over')
    if chats.transcript(sid) is None:
        cli.die("mates own runs in the Claude chat it is about, and this is none")
    if alone:
        return _state(sid, root)
    if a.done:
        done(sid)
        print("mates: this chat's work counts as what Wai asked for again")
        return 0
    if chats.private(root):
        cli.die("this is a private folder: its chat is not read, so its work always counts as what "
                "Wai asked for")
    if a.event is not None and len(a.event.strip()) < EVENT_MIN:
        cli.die("--event takes the log line, alert or report itself, so that it can be checked")
    what, event, plan = chats._line(a.what, WHAT_MAX), chats._line(a.event or "", 300), pie.plan()
    s, why = pie.pick(root, plan, a.slice, event) if plan.slices else (None, None)
    why = why or (None if s in plan.ladder else pie.line())
    if why:
        cli.die(f"do not start this: {why}. What Wai asks for goes on as always", 1)
    save(sid, what, s.folder if s else root, s.kind if s else "", event)
    until = "until she types here, The Envoy passes on her words, or `mates own --done`"
    if s in plan.ladder:
        print(f"mates: {pie.label(s)}, a step of the ladder: {what}. Its event: {event}. Fix that "
              f"and nothing more, then run `mates own --done`: the step is empty again. It counts "
              f"{until}")
    else:
        print(f"mates: work you chose yourself{f' ({pie.label(s)})' if s else ''}: {what}. "
              "Followers go first to what Wai asked for, then to the ladder, then by the shares of "
              f"the pie; it stops when usage reaches the pace line. This holds {until}")
    return 0
