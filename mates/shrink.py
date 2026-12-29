"""Shorten a big idle chat to a summary shortly before Claude's cache of it runs out (owner rule,
2026-12-27). Within an hour of its last reply a chat's next message reads the conversation from the
cache; later all of it is sent again, at up to $3. So once a chat has been idle for about 50
minutes, mates types Claude Code's own /compact into it, while reading it is still cheap.

A chat that only waits for its background jobs counts as idle: a job runs on through /compact and
still reports to its chat. Left alone: a chat that works or asks something; one with words in its
input box or scrolled back; one she used in the last minutes; a private folder; The Envoy's chat."""
import contextlib
import json
import os

import chats
import cli
import jobs
import leadprice
import leadwake

MIN_TOKENS = 250_000
IDLE_S = 50 * 60   # since the last reply
LATE_S = 3 * 60    # not begun this close to the cache's end: a summary takes about a minute
AWAY_S = 5 * 60    # she has not touched the pane for this long
LOOK_S = 60
ASK = ("/compact [mates, idle for 50 minutes] Keep: each open task and where it stands; each job "
       "still running and what to do with its result; what waits on Wai, with its numbers and "
       "option letters; her decisions and standing rules, in her words; what was agreed with "
       "other chats; the last message to her, whole.")


def due(rec, now):
    """When this chat's cache runs out, if it should be shortened now, else None."""
    since = rec.get("statusUpdatedAt")
    if (rec.get("status") not in ("idle", "shell")  # shell: only a background job runs
            or not isinstance(since, (int, float))
            or now - since / 1000 < IDLE_S - AWAY_S or chats.private(rec["cwd"])):
        return None
    size = leadprice.next_message(chats._end(rec.get("sessionId")), now)
    if not size or size["tokens"] < MIN_TOKENS:
        return None
    left = size["until"] - now
    return size["until"] if LATE_S < left <= leadprice.CACHE_S - IDLE_S else None


def pane_of(rec):
    """The chat's tmux pane, or None when it is not one of this tmux server's: the record names the
    pane only by its number there."""
    pane = str(rec.get("tmux") or "").rpartition(".")[2]
    if not pane.startswith("%"):
        return None
    shell = cli._tmux_out("display-message", "-p", "-t", pane, "#{pane_pid}").strip()
    procs = jobs._procs()
    return pane if shell in map(str, [rec["pid"], *jobs._above(rec["pid"], procs)]) else None


def _pane(rec, now):
    """The chat's tmux pane, or None: when there is none here, or when she used it just now."""
    pane = pane_of(rec)
    if pane is None:
        return None
    for line in cli._tmux_out("list-clients", "-F", "#{client_activity} #{pane_id}").splitlines():
        at, _, shown = line.partition(" ")
        if shown == pane and now - int(at) < AWAY_S:
            return None
    return pane


def tick(mem, now):
    """Look at every chat, at most once a minute. `mem` is the watcher's memory: a chat is typed
    into once for each time its cache runs out, whatever came of it. Returns the names."""
    if now - mem.get("at", 0) < LOOK_S:
        return []
    mem["at"], done = now, []
    for rec in chats.live():
        sid = rec.get("sessionId")
        until = due(rec, now)
        if until is None or mem.get(sid) == until:
            continue
        with contextlib.suppress(RuntimeError, OSError, ValueError):
            pane = _pane(rec, now)
            if pane and leadwake.type_into(pane, ASK):
                mem[sid] = until
                done.append(rec.get("name") or os.path.basename(rec["cwd"]))
                _note(rec, now)
    return done


def _note(rec, now):
    """One line per chat shortened, in ~/.claude/mates/shrunk.jsonl."""
    with open(cli.LOG.parent / "shrunk.jsonl", "a") as f:
        row = {"ts": int(now), "folder": rec["cwd"], "session": rec["sessionId"]}
        f.write(json.dumps(row) + "\n")
