"""`mates own`: the ladder and the pie limit only work a chat chose itself. What Wai asked for,
typed in the chat or passed on by the CEO with her words, is never held back."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import time

import pytest

import cli  # first: the command modules import it back
import ownwork
import panes
import pie
import priority
import usage
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_ceo_priority import _slots

HUMAN = {"kind": "human"}
CEO = {"kind": "peer", "name": "CEO", "from": "uds:/x.sock"}
RELAY = 'Wai asked for this. Check: ~/.claude/wai_said.py "do the thing"'


def _get(w, folder, text, origin, queued=False):
    """`text` arrives in the chat of `folder`."""
    row = {"type": "user", "origin": origin, "message": {"content": text}}
    if queued:
        prompt = [{"type": "text", "text": text}]
        row = {"type": "attachment", "attachment": {"type": "queued_command", "origin": origin,
                                                    "prompt": prompt}}
    with open(w.say(folder), "a") as f:
        f.write(json.dumps(row) + "\n")


@pytest.fixture
def two(w, monkeypatch):
    """`top` works under its share; `low`, over its own, is the chat that asks."""
    for f in ("top", "low"):
        w.chat(f, status="busy")
        w.own(f)
    w.plan(pie=[("top", 3), ("low", 1)])
    monkeypatch.setattr(pie, "spent", lambda now=None: {
        pie.Slice(str(w.src / "top")): 3, pie.Slice(str(w.src / "low")): 7})
    ownwork.done(w.sid("low"))
    w.at("low", monkeypatch)
    return w


def _low(w, monkeypatch, maximum=4, rows=()):
    return _slots(monkeypatch, w.src / "low", maximum, rows)


def test_what_wai_asked_for_is_never_held_back(two, monkeypatch):
    s = _low(two, monkeypatch, 1)
    assert (s["followers"], s["kept"]) == (1, [])


def test_self_chosen_work_follows_the_shares(two, monkeypatch, capsys):
    rc, out, _ = _run(capsys, "own", "tidy the docs")
    assert rc == 0 and "tidy the docs" in out
    s = _low(two, monkeypatch, 1)  # low is over its share: 70% used, 25% its part
    assert (s["followers"], s["kept"]) == (1, [])  # top is at work and has asked for none
    ownwork.asks(two.sid("top"))
    s = _low(two, monkeypatch, 1)
    assert (s["followers"], s["kept"]) == (0, ["top"]) and "kept for top" in usage.closed_why(s)
    s = _low(two, monkeypatch, 4)
    assert (s["followers"], s["kept"]) == (3, ["top"])  # what top does not need is low's
    two.at("top", monkeypatch)
    assert _slots(monkeypatch, two.src / "top", 1)["followers"] == 1  # low's asking holds no one


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("text, origin, hers", [
    ("please fix the door", HUMAN, True),
    (RELAY, CEO, True), (RELAY, {**CEO, "name": "The Envoy"}, True),
    (RELAY, {**CEO, "name": "Pi"}, False),
    ("Please pause your own work for now.", CEO, False),
    (f"{RELAY} It is a rule, no task. {ownwork.GOES_ON}", CEO, False),
    (f"Fix the door. {ownwork.GOES_ON}", HUMAN, True),
    (RELAY, {"kind": "peer", "name": "SoX"}, False),
    ("[mates retro] OPEN-QUESTIONS.md changed.", HUMAN, False),
    ("<task-notification> done", {"kind": "task-notification"}, False),
])
def test_only_her_own_message_ends_it(two, monkeypatch, capsys, queued, text, origin, hers):
    _get(two, "low", "an older request", HUMAN)
    _run(capsys, "own", "tidy the docs")
    ownwork.asks(two.sid("top"))
    assert _low(two, monkeypatch)["followers"] == 3
    _get(two, "low", text, origin, queued)
    assert _low(two, monkeypatch)["followers"] == (4 if hers else 3)
    two.say("low", "Working on.")
    assert _low(two, monkeypatch)["followers"] == (4 if hers else 3)  # and it stays so


def test_the_ceo_is_told_the_words_that_let_it_go_on():
    for name in ("ceo.md", "lead.md"):
        assert f"`{ownwork.GOES_ON}`" in (cli.HERE / name).read_text()


def test_done_ends_it(two, monkeypatch, capsys):
    _run(capsys, "own", "tidy the docs")
    assert _run(capsys, "own", "--done")[0] == 0
    assert _low(two, monkeypatch)["followers"] == 4


def test_a_slot_is_kept_for_any_chat_on_her_work(two, monkeypatch, capsys):
    """Also for one that is not in the pie; not for one on work it chose itself."""
    two.chat("misc", status="busy")
    two.at("top", monkeypatch)
    s = _slots(monkeypatch, two.src / "top", 4)
    assert (s["followers"], sorted(s["kept"])) == (2, ["low", "misc"])
    s = _slots(monkeypatch, two.src / "top", 4, rows=[two.src / "low"])
    assert (s["followers"], s["kept"]) == (2, ["misc"])
    two.own("misc")
    s = _slots(monkeypatch, two.src / "top", 4, rows=[two.src / "low"])
    assert (s["followers"], s["kept"]) == (3, [])


def test_with_nothing_saved_only_her_work_and_the_pace_line_come_first(two, monkeypatch, capsys):
    two.config("priorities", "")
    _run(capsys, "own", "tidy the docs")
    s = _low(two, monkeypatch)
    assert (s["followers"], s["kept"]) == (4, [])
    two.usage(used=60)
    assert _low(two, monkeypatch)["followers"] == 0
    assert _run(capsys, "own", "--done")[0] == 0 and _low(two, monkeypatch)["followers"] == 4


def test_followers_says_which_kind_of_work_its_number_is_for(two, monkeypatch, capsys):
    monkeypatch.setattr(panes, "_records", lambda: [])
    rc, out, _ = _run(capsys, "followers")
    assert rc == 0 and "mates own" in out
    _run(capsys, "own", "tidy the docs")
    rc, out, _ = _run(capsys, "followers")
    assert rc == 0 and "chose itself: tidy the docs" in out


def test_the_overview_shows_self_chosen_work(two, monkeypatch, capsys):
    _run(capsys, "own", "tidy the docs")
    monkeypatch.setattr(priority, "cpu_by_chat", lambda recs: {})
    for cmd in ("chats", "priority"):
        out = _run(capsys, cmd)[1]
        assert out.count("on work it chose itself (low): tidy the docs") == 1


def test_a_private_folders_work_counts_as_hers_and_is_not_read(two, monkeypatch, capsys):
    _run(capsys, "own", "tidy the docs")
    two.config("private", f"{two.src}/low\n")
    with monkeypatch.context() as unread:
        unread.setattr(ownwork.chats, "transcript", lambda sid: pytest.fail("read"))
        assert _low(two, monkeypatch)["followers"] == 4
    rc, _, err = _run(capsys, "own", "secret things")
    assert rc != 0 and "private" in err
    assert _low(two, monkeypatch)["followers"] == 4


def test_outside_a_claude_session_or_without_words_it_refuses(two, monkeypatch, capsys):
    assert _run(capsys, "own", "")[0] != 0
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    assert _run(capsys, "own")[0] != 0
    assert _run(capsys, "own", "tidy")[0] != 0
    assert _low(two, monkeypatch)["followers"] == 4


def test_broken_or_missing_files_count_as_her_work(two, monkeypatch, capsys):
    _run(capsys, "own", "tidy the docs")
    state = ownwork.folder() / f"{two.sid('low')}.json"
    state.write_text("{broken")
    assert _low(two, monkeypatch)["followers"] == 4
    _run(capsys, "own", "tidy the docs")
    two.say("low").unlink()
    assert _low(two, monkeypatch)["followers"] == 4


# --- asking for a follower ------------------------------------------------------------------

def _start(capsys):
    return _run(capsys, "log-route", "claude-subagent", "tidy, haiku", "spare", "--why", "design",
                "--outcome", "started", "--model", "haiku")


def test_a_chat_asks_for_a_follower_until_it_starts_one(two, monkeypatch, capsys):
    now, sid = time.time(), two.sid("top")
    two.at("top", monkeypatch)
    monkeypatch.setattr(cli, "_lead_root", lambda: str(two.src / "top"))
    assert not ownwork.asked(sid)
    assert _run(capsys, "followers")[0] == 0 and ownwork.asked(sid)
    assert ownwork.asked(sid, now + ownwork.ASKED_S - 60)
    assert not ownwork.asked(sid, now + ownwork.ASKED_S + 60)
    assert _start(capsys)[0] == 0 and not ownwork.asked(sid)
    monkeypatch.setattr(usage, "closed_why", lambda h: "every slot taken")
    assert _start(capsys)[0] == 1 and ownwork.asked(sid)  # refused: it still wants one
    _run(capsys, "own", "--done")
    assert not ownwork.asked(sid)
    _run(capsys, "followers")
    assert not ownwork.asked(sid)  # her work needs no asking: its slot is kept anyway


def test_a_slot_waits_for_a_chat_that_can_take_it_now(two, monkeypatch, capsys):
    _run(capsys, "own", "tidy the docs")
    ownwork.asks(two.sid("top"))
    assert _low(two, monkeypatch, rows=[two.src / "top"])["kept"] == ["top"]  # it wants a second
    two.chat("top", status="shell")  # its turn is over, only a background job runs
    assert _low(two, monkeypatch)["kept"] == []


def test_the_rules_name_how_long_a_slot_waits():
    for name in ("ceo.md", "lead.md"):
        assert f"for {ownwork.ASKED_S // 60} minutes" in (cli.HERE / name).read_text()


def test_alone_it_says_how_things_stand(two, monkeypatch, capsys):
    monkeypatch.setattr(pie, "line", lambda: None)
    rc, out, _ = _run(capsys, "own")
    assert rc == 0 and "counts as what Wai asked for" in out and "may start" in out
    _run(capsys, "own", "tidy the docs")
    rc, out, _ = _run(capsys, "own")
    assert rc == 0 and "chose itself: tidy the docs. It may go on" in out
    monkeypatch.setattr(pie, "line", lambda: "the line is reached")
    assert "may not go on now: the line is reached" in _run(capsys, "own")[1]
    _run(capsys, "own", "--done")
    assert "may not start now: the line is reached" in _run(capsys, "own")[1]
    assert _run(capsys, "own", "  ")[0] == 2  # an empty text is a slip


def test_a_row_says_whose_work_the_free_slots_are_for(two, monkeypatch, capsys):
    import followerlog
    ownwork.asks(two.sid("top"))
    _low(two, monkeypatch)
    root = str(two.src / "low")
    row = followerlog.switch_now(root)
    assert row["own"] is False and "kept" not in row
    _run(capsys, "own", "tidy the docs")
    row = followerlog.switch_now(root)
    assert (row["own"], row["kept"], row["free"], row["max"]) == (True, ["top"], 2, 3)
    assert "held" not in row


def test_a_row_says_when_its_own_work_was_allowed(w, monkeypatch, capsys):
    w.chat("low", status="busy")
    w.plan(ladder=["low"], pie=[("low", 1)])
    w.at("low", monkeypatch)
    import followerlog
    root, on = str(w.src / "low"), {"on": True, "day": 3, "followers": 2}
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(on))
    assert "own_since" not in followerlog.switch_now(root)
    before = int(time.time())
    assert _run(capsys, "own", "tidy the docs")[0] == 0
    monkeypatch.setattr(usage, "read", lambda *a, **k: {"on": False, "day": 3, "followers": 0})
    row = followerlog.switch_now(root)
    assert (row["state"], row["own"]) == ("off", True) and "own_step" not in row
    assert before <= ownwork.logrec.epoch(row["own_since"]) <= time.time()
    _run(capsys, "own", "fix the 502", "--event", "502 for 12 viewers since 20:01")
    assert followerlog.switch_now(root)["own_step"] is True
    ownwork.done(w.sid("low"))
    assert pie.plan().slices and "own_since" not in followerlog.switch_now(root)
