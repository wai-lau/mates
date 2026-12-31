"""What mates reads from OpenCode's session database (Qwen-writable, so every read is budgeted,
read-only and checked): replies, activity, auto-continues and token use. No mates imports."""
import contextlib
import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path


def _qwen():
    return os.environ.get("MATES_QWEN") or str(Path(__file__).resolve().parent.parent / "bin" / "qwen")


def opencode_db(root):
    # QWEN_ROOT names the repo: run without it, bin/qwen takes a hand launch, which may mount
    # only a project under ~/src
    out = subprocess.run([_qwen(), "opencode-dir"], cwd=root, check=True, capture_output=True, text=True,
                         env={**os.environ, "QWEN_ROOT": str(root)}).stdout
    return Path(out.strip()) / "opencode.db"


# The database file is bound read-write into Qwen's sandbox, so Qwen controls what mates reads:
# a recursive view in place of `message` would make a query run forever, and a corrupt or
# unreadable file raises. Every connection therefore gets a time budget (a progress handler
# aborts the running query with sqlite3.OperationalError once it is spent), is read-only and
# query_only, and must hold real tables `session`, `message` and `part`. Any failure is a
# sqlite3.Error; each caller has its own can't-read answer.
DB_BUDGET_S = 5.0
CHATS_BUDGET_S = 30.0  # the retro reads a whole day of every session
DB_TABLES = ("session", "message", "part")


@contextlib.contextmanager
def _ro(db, budget=None, need=DB_TABLES):
    deadline = time.monotonic() + (budget if budget is not None else DB_BUDGET_S)
    con = sqlite3.connect(Path(db).absolute().as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
        con.execute("PRAGMA query_only = ON")
        real = {n for (n,) in con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE 'CREATE VIRTUAL%'")}
        if not set(need) <= real:
            raise sqlite3.DatabaseError(f"the OpenCode database lacks a real {'/'.join(need)} table")
        yield con
    finally:
        con.close()


def _data(raw):
    """A message's data as a dict, or None when it is not valid JSON or not an object."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _completed(data):
    """`time.completed` of a message (epoch ms), or None; a `time` that is no object is None."""
    t = data.get("time")
    return t.get("completed") if isinstance(t, dict) else None


def reply_finished(data):
    """The one rule for "is this assistant message a finished reply" (state, mid-reply and
    usage all use it): completed (`time.completed` set), and not a step that ends in tool
    calls, unless that step stopped on an error (an Escape abort ends the reply)."""
    if data.get("role") != "assistant" or not _completed(data):
        return False
    return data.get("finish") != "tool-calls" or bool(data.get("error"))


def reply_compaction(data):
    """True for an assistant message that is a compaction (`summary` set, or `mode`/`agent`
    "compaction"): stored as a finished reply, but OpenCode carries on after an automatic one."""
    return data.get("role") == "assistant" and bool(
        data.get("summary") or "compaction" in (data.get("mode"), data.get("agent")))


def _last_write(con, sess):
    """When OpenCode last wrote a message or part of `sess` (epoch ms), or None."""
    return con.execute("SELECT max(t) FROM (SELECT max(time_updated) t FROM message WHERE session_id = ? "
                       "UNION ALL SELECT max(time_updated) FROM part WHERE session_id = ?)",
                       (sess, sess)).fetchone()[0]


def last_activity(worktree, db):
    """When OpenCode last wrote a message or part in any session run in `worktree` (epoch s),
    or None with none or when the database cannot be read."""
    if not Path(db).exists():
        return None
    try:
        with _ro(db) as con:
            row = con.execute(
                "SELECT max(t) FROM (SELECT max(time_updated) t FROM message WHERE session_id IN "
                "(SELECT id FROM session WHERE directory = ?) UNION ALL SELECT max(time_updated) FROM part "
                "WHERE session_id IN (SELECT id FROM session WHERE directory = ?))",
                (str(worktree), str(worktree))).fetchone()
    except sqlite3.Error:
        return None
    return row[0] / 1000 if row and row[0] else None


def opencode_session(worktree, db):
    """The newest top-level OpenCode session run in `worktree`, or None."""
    if not Path(db).exists():
        return None
    try:
        with _ro(db, need=("session",)) as con:
            row = con.execute("SELECT id FROM session WHERE directory = ? AND parent_id IS NULL "
                              "ORDER BY time_updated DESC LIMIT 1", (str(worktree),)).fetchone()
    except sqlite3.Error:
        return None  # can't read: as if there were no session
    return row[0] if row else None


def opencode_state(sess, db, since, stale_s):
    """ "idle" or "busy" for an OpenCode session sent a message at `since` (epoch s).
    The one busy rule (send, check and wait all use it):
    - idle if the newest message came after `since` and is a finished assistant
      reply (`time.completed` set, and not a step that ends in tool calls);
    - idle if nothing in the session was updated for STALE_S and `since` is
      older than that, so a crashed OpenCode stops counting as busy;
    - otherwise busy (right after a paste, before any reply, this is busy)."""
    now = time.time()
    newest, last = None, None
    if Path(db).exists():
        try:
            with _ro(db) as con:
                newest = con.execute("SELECT time_created, data FROM message WHERE session_id = ? "
                                     "ORDER BY time_created DESC, id DESC LIMIT 1", (sess,)).fetchone()
                last = _last_write(con, sess)
        except sqlite3.Error:
            newest, last = None, None  # can't read: as with no database, so only the clock decides
    if newest and newest[0] > since * 1000:
        data = _data(newest[1])
        # A compaction is stored as a finished reply, but OpenCode carries on after it.
        if data and reply_finished(data) and not reply_compaction(data):
            return "idle"
    quiet = last is None or now - last / 1000 > stale_s
    if quiet and now - since > stale_s:
        return "idle"
    return "busy"


# After an automatic compaction OpenCode sends itself two user messages: an empty one (only a
# "compaction" part) that asks for the summary, then this line as a synthetic text part.
OPENCODE_CONTINUE = "Continue if you have next steps, or stop and ask for clarification if you are unsure how to proceed."
PEOPLE_PARTS = ("file", "agent", "subtask")  # parts only a person's message has (attachments, @mentions)


def _opencode_own(parts):
    """True for a user message OpenCode wrote itself: no text (its compaction request), or
    exactly its continue line. A part that will not parse, or an attachment, is a person's."""
    try:
        parts = [json.loads(p) for p in parts]
    except ValueError:
        return False
    if not all(isinstance(p, dict) for p in parts) or any(p.get("type") in PEOPLE_PARTS for p in parts):
        return False
    text = "".join(str(p.get("text") or "") for p in parts if p.get("type") == "text").strip()
    return text in ("", OPENCODE_CONTINUE)


def auto_continued(worktree, db, since):
    """True when there are user messages in `worktree`'s top-level OpenCode sessions from
    `since` (epoch s) on, and OpenCode sent every one itself (_opencode_own): Qwen is
    replying only because OpenCode continued it after compacting. A message from a lead or
    from Wai makes it False. Message text is only compared with OpenCode's line, never
    returned. Subagent sessions do not count: their prompts come from Qwen."""
    if not Path(db).exists():
        return False
    own = []
    try:
        with _ro(db) as con:
            rows = con.execute("SELECT m.id, m.data FROM session s JOIN message m ON m.session_id = s.id "
                               "WHERE s.directory = ? AND s.parent_id IS NULL AND m.time_created >= ?",
                               (str(worktree), int(since * 1000))).fetchall()
            for mid, raw in rows:
                data = _data(raw)
                if data is None:
                    return False
                if data.get("role") == "user":
                    parts = [p for (p,) in con.execute("SELECT data FROM part WHERE message_id = ?", (mid,))]
                    own.append(_opencode_own(parts))
    except sqlite3.Error:
        return False  # can't read: never claim OpenCode alone spoke
    return bool(own) and all(own)


def opencode_mid_reply(sess, db):
    """When OpenCode last wrote to `sess` (epoch s) if its newest assistant message is
    mid-reply, else None. Mid-reply: not completed (streaming, or waiting for the model), or
    a step that ended in tool calls, so more steps come, unless it stopped on an error (an
    Escape aborts with one). A compaction summary is not mid-reply: after an automatic one
    OpenCode starts a new reply, after a /compact by hand none comes."""
    if sess is None or not Path(db).exists():
        return None
    try:
        with _ro(db) as con:
            newest = None
            for (raw,) in con.execute("SELECT data FROM message WHERE session_id = ? "
                                      "ORDER BY time_created DESC, id DESC", (sess,)):
                data = _data(raw)
                if data and data.get("role") == "assistant":
                    newest = data
                    break
            if newest is None or reply_finished(newest):
                return None
            last = _last_write(con, sess)
    except sqlite3.Error:
        return None  # can't read: not mid-reply (the screen decides busy)
    return last / 1000 if last else None


def opencode_usage(worktree, db, since):
    """(tokens, compactions, last_reply_s) summed over all top-level OpenCode sessions
    in `worktree` for assistant messages created at or after `since` (epoch s).
    tokens = sum of `tokens.input + tokens.output`; compactions = count of messages
    with `summary` true or `mode`/`agent` "compaction"; last_reply_s = newest
    `time.completed` (epoch s) or None."""
    tokens, compactions, last = 0, 0, None
    if not Path(db).exists():
        return tokens, compactions, last
    with _ro(db) as con:  # a failure is sqlite3.Error: the callers say what they do about it
        rows = con.execute("SELECT m.data FROM session s JOIN message m ON m.session_id = s.id "
                           "WHERE s.directory = ? AND s.parent_id IS NULL AND m.time_created >= ?",
                           (str(worktree), int(since * 1000))).fetchall()
    for (raw,) in rows:
        data = _data(raw)
        if data is None or data.get("role") != "assistant":
            continue
        try:
            t = data.get("tokens") or {}
            tokens += int(t.get("input") or 0) + int(t.get("output") or 0)
        except (ValueError, TypeError, AttributeError):
            pass  # a token count Qwen mangled is not a count
        if reply_compaction(data):
            compactions += 1
        done = _completed(data)
        if isinstance(done, (int, float)) and done and (last is None or done / 1000 > last):
            last = done / 1000
    return tokens, compactions, last


def opencode_models(worktree, db, since):
    """The sorted, distinct model names of the assistant messages `opencode_usage` counts: the
    same worktree, the same top-level sessions, the same `since` (epoch s). A message whose
    `modelID` is missing, not a string, or empty names no model. [] with none or no database;
    an unreadable database raises, as in `opencode_usage`."""
    if not Path(db).exists():
        return []
    with _ro(db) as con:  # a failure is sqlite3.Error: the callers say what they do about it
        rows = con.execute("SELECT m.data FROM session s JOIN message m ON m.session_id = s.id "
                           "WHERE s.directory = ? AND s.parent_id IS NULL AND m.time_created >= ?",
                           (str(worktree), int(since * 1000))).fetchall()
    models = set()
    for (raw,) in rows:
        data = _data(raw)
        if data is None or data.get("role") != "assistant":
            continue
        name = data.get("modelID")
        if isinstance(name, str) and name.strip():
            models.add(name)
    return sorted(models)


STALL_GAP_S = 600  # a silence longer than this is a stall: a streaming reply writes far more often


def opencode_stalls(worktree, db, since):
    """Seconds since `since` (epoch s) in which OpenCode wrote nothing to any top-level session of
    `worktree` for over STALL_GAP_S: a hung stream or a timeout, kept apart from Qwen's working time
    (one step's 3.9 h of an OpenCode stream timeout counted as Qwen's work, 2026-11-30)."""
    if not Path(db).exists():
        return 0
    with _ro(db) as con:
        rows = con.execute(
            "SELECT t FROM (SELECT m.time_created AS t FROM message m JOIN session s ON m.session_id = s.id "
            "WHERE s.directory = ? AND s.parent_id IS NULL UNION ALL SELECT m.time_updated FROM message m "
            "JOIN session s ON m.session_id = s.id WHERE s.directory = ? AND s.parent_id IS NULL UNION ALL "
            "SELECT p.time_updated FROM part p JOIN session s ON p.session_id = s.id "
            "WHERE s.directory = ? AND s.parent_id IS NULL) WHERE t >= ? ORDER BY t",
            (str(worktree), str(worktree), str(worktree), int(since * 1000))).fetchall()
    stalled, prev = 0.0, since
    for (t,) in rows:
        gap = t / 1000 - prev
        if gap > STALL_GAP_S:
            stalled += gap
        prev = max(prev, t / 1000)
    return round(stalled)
