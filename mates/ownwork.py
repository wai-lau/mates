"""What a chat works on: something the owner asked for, or work it chose itself.

The order of projects and their shares (priority.py) are for using the quota while she is away; what
she asks for comes first, whatever its project (owner rule, 2026-12-26). No record says when her
request is done and a chat goes on to an idea of its own, so the chat says it: `mates own "<what>"`.
Until then its work counts as hers. It counts as hers again when she types in that chat, when the
CEO passes on her words (with the command that checks them), or at `mates own --done`."""
import json
import os
import time
from pathlib import Path

import chats
import cli

MAX_READ = 64 << 20  # more than this in the transcript since the last look: unknown, so hers
KEEP_S = 30 * 86400
WHAT_MAX = 120


def folder():
    return Path(cli.LOG).parent / "own-work"


def save(sid, what):
    """Chat `sid` turns to work it chose itself; only what comes in from now on can end that."""
    d, talk = folder(), chats.transcript(sid)
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob("*.json"):
        if old.stat().st_mtime < time.time() - KEEP_S:
            old.unlink(missing_ok=True)
    _write(d / f"{sid}.json", {"what": what, "at": talk.stat().st_size if talk else 0})


def _write(path, st):
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, path)


def _from_her(raw):
    """Whether this transcript line is a message the owner typed in the chat, or the CEO's with her
    words in it. mates types too ("[mates retro] ..."), and the CEO also writes for itself."""
    if b'"origin"' not in raw:
        return False
    try:
        d = json.loads(raw)
        att = d.get("attachment") or {}
        origin = d.get("origin") or att.get("origin") or {}
        said = att.get("prompt") if att else (d.get("message") or {}).get("content")
        if isinstance(said, list):
            said = "\n".join(p.get("text") or "" for p in said)
        kind = origin.get("kind")
    except (ValueError, AttributeError, TypeError):
        return False
    if kind == "human":
        return not str(said).lstrip().startswith("[mates")
    return kind == "peer" and origin.get("name") == "CEO" and "wai_said.py" in str(said)


def chosen(sid, cwd):
    """What chat `sid` in folder `cwd` chose to work on itself, or None: its work is the owner's,
    or nothing says otherwise. A private folder's transcript is not read: its work is hers."""
    path = folder() / f"{sid}.json"
    if not sid or not path.exists() or chats.private(cwd):
        return None
    try:
        st, talk = json.loads(path.read_text()), chats.transcript(sid)
        what, at = str(st["what"]), int(st["at"])
        with open(talk, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            if at <= size <= at + MAX_READ:
                f.seek(at)
                new = f.read(size - at)
                new = new[:new.rfind(b"\n") + 1]
                if not any(_from_her(raw) for raw in new.splitlines()):
                    if new:
                        _write(path, {"what": what, "at": at + len(new)})
                    return what
        path.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError, TypeError):
        pass  # unreadable: hers
    return None


def mine(root):
    """`chosen` for the chat this command runs in."""
    return chosen(os.environ.get("CLAUDE_CODE_SESSION_ID"), root) if root else None


def shown(rec):
    """What the overviews add to a chat's state."""
    what = chosen(rec.get("sessionId"), rec["cwd"])
    return f", on work it chose itself: {chats._line(what, WHAT_MAX)}" if what else ""


def own(args):
    """Say that this chat now works on something it chose itself, or no longer does."""
    p = cli._parser("own", 'mates own "<what>" | --done')
    p.add_argument("what", nargs="?")
    p.add_argument("--done", action="store_true")
    a = p.parse_args(args)
    sid, root = os.environ.get("CLAUDE_CODE_SESSION_ID"), cli._lead_root()
    if a.done == bool((a.what or "").strip()):
        cli.die('say what you chose to work on: mates own "<what>", or --done when that is over')
    if chats.transcript(sid) is None:
        cli.die("mates own runs in the Claude chat it is about, and this is none")
    if a.done:
        (folder() / f"{sid}.json").unlink(missing_ok=True)
        print("mates: this chat's work counts as what Wai asked for again")
        return 0
    if chats.private(root):
        cli.die("this is a private folder: its chat is not read, so its work always counts as what "
                "Wai asked for")
    save(sid, chats._line(a.what, WHAT_MAX))
    print(f"mates: work you chose yourself: {chats._line(a.what, WHAT_MAX)}. Wai's order of "
          "projects and their shares now apply to your followers, until she types here, the CEO "
          "passes on her words, or `mates own --done`")
    return 0
