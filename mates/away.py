"""The guard on The Envoy's chat while Wai's last words there came from the wall away from home
(owner rule, 2026-12-29: enforced by code, not left to The Envoy). `ceo.start` gives it to Claude
Code as a hook in front of every tool call: only what may() lists goes through, whatever the text
said.

It is on from the moment `mates wall-say` types a text marked AWAY (note(), written before the
paste) until she types a text herself, at the computer, in the app, or on the wall at home. News
from a watch, another chat's message, a restart and a summary of the chat do not end it. On any
error the call is refused (`onFailure`), and wall-say types no such text into a chat that runs
without the hook. What it cannot see: what The Envoy writes in its answer, and what another chat
does with a request that it passes on."""
import itertools
import json
import os
import re
import shlex
import sys
import time
from datetime import datetime
from pathlib import Path

AWAY, HOME = "[pi] ", "[pi home] "
MARKS = (AWAY, "[wall] ")  # the first texts had the second one
SCRIPTS = ("[mates", "[/restart]")  # typed by a script, so not by her
NOTE = Path.home() / ".claude" / "mates" / "wall-away"  # when the last such text was typed
BOARD = Path.home() / ".config" / "mates" / "board"  # the id of the doc The Envoy keeps for her
FIRST_LINE = ("[pi] Wai's last text to me came from the wall, away from home. Take this as "
              "ordinary work only: no dangerous change, and no sensitive data in your answer.")
BLOCK = 1 << 20
# Tools that only look, at nothing private
LOOK = {"ToolSearch", "ListAgents", "WebSearch", "ReadNotifications",
        "mcp__claude-code-remote__list_events", "mcp__claude_ai_Claude_Docs__guide"}
DOC = {"mcp__claude_ai_Claude_Docs__read", "mcp__claude_ai_Claude_Docs__update"}
# Whole commands: nothing else of the shell is let in, such as a variable or a redirect
COMMAND = re.compile("|".join((
    r"date(?: -u)?", r"uptime(?: -s)?", r"free -[hgm]", r"df -h(?: /(?:mnt/[a-z])?)*",
    r"pace-headroom", r"cd (?:~|/home/\w+)/src", r"mates (?:chats|followers|priority)",
    r"mates watch(?: --every \d+)?", r"mates open [\w.-]+",
    r'(?:python3 )?~/\.claude/wai_said\.py "[^"$`\\!\n]+"')))
FILTER = re.compile(r"cut -c\d*-?\d*|(?:head|tail) -(?:n ?)?\d+")


def settings(script=__file__):
    """What `claude --settings` needs to run the guard."""
    hook = {"type": "command", "command": f"python3 {shlex.quote(os.path.abspath(script))}",
            "timeout": 10, "onFailure": "block"}
    return {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}


def guarded(pid, proc=Path("/proc")):
    """Whether the Claude Code process `pid` was started with this guard."""
    argv = (proc / str(pid) / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
    want = settings()["hooks"]["PreToolUse"][0]
    for flag, value in itertools.pairwise(argv):
        if flag == "--settings":
            try:
                return want in json.loads(value)["hooks"]["PreToolUse"]
            except (ValueError, KeyError, TypeError):
                return False
    return False


def note():
    """Turn the guard on. Returns what undo() needs, for a text that was not typed after all."""
    before = NOTE.read_text() if NOTE.exists() else None
    new = NOTE.with_suffix(".new")
    new.write_text(f"{time.time()}\n")
    new.replace(NOTE)
    return before


def undo(before):
    if before is None:
        NOTE.unlink(missing_ok=True)
    else:
        NOTE.write_text(before)


def _lines_from_end(path):
    with open(path, "rb") as f:
        at, rest = f.seek(0, os.SEEK_END), b""
        while at:
            size = min(BLOCK, at)
            at -= size
            f.seek(at)
            first, *lines = (f.read(size) + rest).split(b"\n")
            yield from reversed(lines)
            rest = first
        yield rest


def _typed(raw):
    """(when, what) a person typed in this transcript line, or None. The origin is Claude Code's:
    another chat, a finished job or a tool has another one, a summary of the chat has none."""
    if b'"human"' not in raw:
        return None
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    said, by = (d.get("message") or {}).get("content"), d.get("origin")
    if d.get("type") == "attachment":
        a = d.get("attachment") or {}
        said, by = a.get("prompt"), a.get("origin")
    elif d.get("type") != "user":
        return None
    if d.get("isSidechain") or not isinstance(by, dict) or by.get("kind") != "human":
        return None
    if not isinstance(said, str):
        said = "\n".join(p.get("text") or "" for p in said or [])
    if said.startswith(SCRIPTS):
        return None
    return datetime.fromisoformat(d["timestamp"]).timestamp(), said


def is_away(talk):
    """Whether her last words came from away. The transcript may lag, the note never does."""
    noted = float(NOTE.read_text()) if NOTE.exists() else 0
    last = next(filter(None, map(_typed, _lines_from_end(talk))), None) if Path(talk).exists() \
        else None
    if last is None:
        return noted > 0
    return last[1].startswith(MARKS) or noted >= last[0]


def _bash(given, tasks):
    if given.get("dangerouslyDisableSandbox"):
        return False
    # its own background jobs' output, which is how the news of `mates watch` is read
    output = re.compile(rf"cat {re.escape(tasks)}\w+\.output")
    for part in re.split(r"\s*(?:;|&&|\n)\s*", given.get("command", "").strip()):
        first, *filters = re.split(r" *\| *", part)
        if not (COMMAND.fullmatch(first) or output.fullmatch(first)) \
                or not all(FILTER.fullmatch(f) for f in filters):
            return False
    return True


def may(tool, given, tasks):
    """None when the call may go through while she is away, else what to do instead."""
    if tool in LOOK or (tool == "Bash" and _bash(given, tasks)):
        return None
    if tool == "Read" and re.fullmatch(rf"{re.escape(tasks)}\w+\.output",
                                       given.get("file_path", "")):
        return None
    if tool == "SendMessage":
        said = given.get("message")
        if isinstance(said, str) and said.split("\n")[0] == FIRST_LINE:
            return None
        return f"Send it with this as its first line, alone and word for word: {FIRST_LINE}"
    if tool in DOC and BOARD.exists():
        ids = {(given.get(k) or {}).get("id") for k in ("ref", "container")}
        if BOARD.read_text().strip() in ids - {None, ""}:
            return None
    return ("It waits until she writes at the computer, in the app or from home. Tell her only "
            "that, and do not look for another way.")


def main():
    hook = json.loads(sys.stdin.read())
    talk = hook["transcript_path"]
    if not is_away(talk):
        return 0
    own = f"{Path(talk).parent.name}/{hook['session_id']}"
    tasks = f"/tmp/claude-{os.getuid()}/{own}/tasks/"  # noqa: S108 (Claude Code's own folder)
    why = may(hook["tool_name"], hook["tool_input"], tasks)
    if why:
        print(f"[mates] Wai's last text came from the wall, away from home, so this is refused. "
              f"{why}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
