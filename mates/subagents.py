"""Which chats have Claude followers at work now, read from the subagents' own transcripts: a lead
that starts one without a start row is in no other lead's count otherwise (144 of 223 starts had
no row from 2026-12-15 to 12-23)."""
import json
import os
import time
from pathlib import Path

import session

SILENT_S = 11 * 60  # one tool call takes 10 minutes at most; silent for longer, it was stopped
TAIL = 1 << 16
NOT_FOLLOWERS = {"web-fetch", "claude-code-guide", "statusline-setup"}  # they look one thing up


def _lines(path):
    with open(path, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - TAIL))
        lines = f.read().split(b"\n")
    for raw in reversed(lines):
        try:
            yield json.loads(raw)
        except ValueError:  # the first one is cut, the last one may still be written
            continue


def _at_work(path):
    """The folder a subagent works in, or None once it has given its answer."""
    where = None
    for d in _lines(path):
        where = where or d.get("cwd")
        if d.get("type") == "assistant":
            said = d.get("message") or {}
            last = (said.get("content") or [{}])[-1]
            if said.get("stop_reason") == "end_turn" or last.get("name") == "SubagentHandback":
                return None
            break
    return where or "?"


def _kind(path):
    try:
        return json.loads(path.with_suffix(".meta.json").read_text()).get("agentType")
    except (OSError, ValueError):
        return None


def running(now=None):
    """{(the chat's folder as ~/.claude/projects names it, its name): followers at work now}."""
    now = time.time() if now is None else now
    out = {}
    for path in session.PROJECTS_DIR.glob("*/*/subagents/agent-*.jsonl"):
        try:
            if now - path.stat().st_mtime > SILENT_S or _kind(path) in NOT_FOLLOWERS:
                continue
            where = _at_work(path)
        except OSError:
            continue
        if where:
            key = path.parents[2].name
            name = next((p.name for p in (Path(where), *Path(where).parents)
                         if session.repo_key(p) == key), Path(where).name)
            out[key, name] = out.get((key, name), 0) + 1
    return out


def unlogged(repos, starting=None):
    """{name: how many} of the followers at work beyond the start rows, whose repos are `repos`.
    One of the repo `starting` is the one whose row is being written now."""
    rows = [session.repo_key(r) for r in repos]
    if starting:
        rows.append(session.repo_key(starting))
    more = {}
    for (key, name), n in running().items():
        if n > rows.count(key):
            more[name] = more.get(name, 0) + n - rows.count(key)
    return more
