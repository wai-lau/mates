"""What mates reads from OpenCode's database (mates/opencode.py): auto-continues after a
compaction and replies still in progress. The database fixtures live in test_session."""
import json
import time

import pytest

import session
from test_session import _msg, _oc_db, _part, _ses


CONTINUE = "Continue if you have next steps, or stop and ask for clarification if you are unsure how to proceed."


def _user(db, mid, sid, created_s, parts):
    _msg(db, mid, sid, created_s, "user")
    for i, part in enumerate(parts):
        db.execute("INSERT INTO part VALUES (?, ?, ?, ?, ?, ?)",
                   (f"{mid}-{i}", mid, sid, int(created_s * 1000), int(created_s * 1000),
                    part if isinstance(part, str) else json.dumps(part)))
    db.commit()


def _compacted(tmp_path):
    """/w/1 got the lead's brief, then (after `since`) OpenCode's compaction request and
    continue line, with a compaction summary between."""
    now = time.time()
    p = tmp_path / "opencode.db"
    db = _oc_db(p)
    _ses(db, "ses_a", "/w/1", 1000)
    _user(db, "m1", "ses_a", now - 100, [{"type": "text", "text": "[from Claude] fix a.txt"}])
    _user(db, "m2", "ses_a", now - 40, [{"type": "compaction", "auto": True}])
    _msg(db, "m3", "ses_a", now - 39, "assistant", completed_s=now - 35, finish="stop")
    _user(db, "m4", "ses_a", now - 30, [{"type": "text", "text": CONTINUE, "synthetic": True}])
    return now, p, db


def test_auto_continued_after_a_compaction(tmp_path):
    now, p, db = _compacted(tmp_path)
    assert session.auto_continued("/w/1", p, now - 50) is True
    assert session.auto_continued("/w/1", p, now - 200) is False   # the lead's brief is real
    assert session.auto_continued("/w/1", p, now) is False         # nothing since: Qwen is finishing its reply
    assert session.auto_continued("/w/2", p, now - 50) is False
    assert session.auto_continued("/w/1", tmp_path / "missing.db", now - 50) is False
    # a subagent's prompt and another worktree's chat are not messages to this Qwen
    _ses(db, "ses_child", "/w/1", 2000, parent="ses_a")
    _user(db, "c1", "ses_child", now - 20, [{"type": "text", "text": "Search the code for add()"}])
    _ses(db, "ses_x", "/w/2", 2000)
    _user(db, "x1", "ses_x", now - 20, [{"type": "text", "text": "[from Claude] other"}])
    assert session.auto_continued("/w/1", p, now - 50) is True
    # a message in another top-level chat in the same worktree (a /new by hand) is real
    _ses(db, "ses_b", "/w/1", 3000)
    _user(db, "b1", "ses_b", now - 10, [{"type": "text", "text": "and the README too"}])
    assert session.auto_continued("/w/1", p, now - 50) is False


@pytest.mark.parametrize(("parts", "own"), [
    ([], True),                                                       # empty
    ([{"type": "compaction", "auto": True}], True),                   # OpenCode's compaction request
    ([{"type": "text", "text": ""}], True),
    ([{"type": "text", "text": CONTINUE, "synthetic": True}], True),  # its continue line
    ([{"type": "text", "text": "\n" + CONTINUE + "  "}], True),
    ([{"type": "text", "text": "[from Claude] also fix b.txt"}], False),   # a lead's message
    ([{"type": "text", "text": "stop, you are done"}], False),             # Wai typing
    ([{"type": "text", "text": "Continue"}], False),
    ([{"type": "text", "text": CONTINUE}, {"type": "text", "text": "and fix b.txt"}], False),
    ([{"type": "file", "mime": "image/png", "url": "data:"}], False),      # a pasted image, no text
    ([{"type": "text", "text": CONTINUE}, {"type": "file", "mime": "text/plain"}], False),
    ([{"type": "agent", "name": "build"}], False),
    ([{"type": "subtask", "prompt": "x"}], False),
    (["not json"], False),
])
def test_auto_continued_tells_opencode_from_people(tmp_path, parts, own):
    now = time.time()
    p = tmp_path / "opencode.db"
    db = _oc_db(p)
    _ses(db, "ses_a", "/w/1", 1000)
    _user(db, "m1", "ses_a", now - 30, [{"type": "compaction", "auto": True}])
    _user(db, "m2", "ses_a", now - 20, parts)
    assert session.auto_continued("/w/1", p, now - 50) is own


# --- mid-reply in the database (human-music, 2026-11-16 ~23:40: two `mates wait` printed idle
# while both panes were mid-reply; the screen read missed the spinner and nothing asked the
# database). The newest assistant message says whether more is coming.

def _asst(db, mid, created_s, **data):
    data = {"role": "assistant", "time": {"created": int(created_s * 1000)}, **data}
    db.execute("INSERT INTO message VALUES (?, 's', ?, ?, ?)",
               (mid, int(created_s * 1000), int(created_s * 1000), json.dumps(data)))
    db.commit()


@pytest.mark.parametrize(("data", "mid"), [
    ({}, True),                                                    # streaming: not completed
    ({"finish": "tool-calls", "completed": True}, True),           # a step ended in tool calls: more come
    ({"finish": "stop", "completed": True}, False),
    ({"completed": True}, False),                                  # completed with no finish
    ({"finish": "tool-calls", "completed": True, "error": {"name": "MessageAbortedError"}}, False),  # Escape
    ({"finish": "stop", "completed": True, "summary": True, "mode": "compaction"}, False),  # a /compact
])
def test_mid_reply_reads_the_newest_assistant_message(tmp_path, data, mid):
    now = time.time()
    p = tmp_path / "opencode.db"
    db = _oc_db(p)
    _asst(db, "m1", now - 60)  # an older one, never completed: only the newest counts
    data = dict(data)
    if data.pop("completed", False):
        data["time"] = {"created": int((now - 10) * 1000), "completed": int((now - 5) * 1000)}
    _asst(db, "m2", now - 10, **data)
    _part(db, "p1", "m2", "s", now - 3)  # the session's last write
    got = session.opencode_mid_reply("s", p)
    assert (got == pytest.approx(now - 3, abs=0.01)) if mid else got is None


def test_mid_reply_ignores_user_messages_and_missing_data(tmp_path):
    now = time.time()
    p = tmp_path / "opencode.db"
    db = _oc_db(p)
    assert session.opencode_mid_reply("s", p) is None  # no messages
    _asst(db, "m1", now - 20, finish="stop", time={"created": 1, "completed": 2})
    _msg(db, "m2", "s", now - 10, "user")  # sent, no reply row yet: the screen and paste grace decide
    assert session.opencode_mid_reply("s", p) is None
    assert session.opencode_mid_reply(None, p) is None
    assert session.opencode_mid_reply("s", tmp_path / "missing.db") is None


# Time OpenCode wrote nothing for over STALL_GAP_S (a hung stream, a timeout) is kept apart from
# Qwen's working time: one step's 14,102 s held about 3.9 h of an OpenCode stream timeout (2026-11-30).
def test_stalled_time_is_the_sum_of_long_silences(tmp_path):
    from opencode import STALL_GAP_S, opencode_stalls
    p = tmp_path / "opencode.db"
    db = _oc_db(p)
    _ses(db, "s", "/w/1", 1000)
    t0 = 1_000_000.0
    _msg(db, "m1", "s", t0 + 10, "assistant", completed_s=t0 + 60)
    _part(db, "p1", "m1", "s", t0 + 300)            # 4 min after the message: work
    _msg(db, "m2", "s", t0 + 300 + 7200, "assistant", completed_s=t0 + 7600)  # 2 h of silence first
    _part(db, "p2", "m2", "s", t0 + 7600 + STALL_GAP_S - 1)  # just under the gap: work
    assert opencode_stalls("/w/1", p, t0) == 7200
    assert opencode_stalls("/w/2", p, t0) == 0      # another worktree's sessions do not count
    assert opencode_stalls("/w/1", tmp_path / "none.db", t0) == 0
