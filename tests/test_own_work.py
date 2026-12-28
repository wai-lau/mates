"""`mates own`: the ladder and the pie limit only work a chat chose itself. What Wai asked for,
typed in the chat or passed on by the CEO with her words, is never held back."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json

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
    assert (s["followers"], s["kept"], s["over_share"]) == (1, [], None)


def test_self_chosen_work_follows_the_shares(two, monkeypatch, capsys):
    rc, out, _ = _run(capsys, "own", "tidy the docs")
    assert rc == 0 and "tidy the docs" in out
    s = _low(two, monkeypatch, 1)
    assert (s["followers"], s["kept"]) == (0, ["top"])
    s = _low(two, monkeypatch, 4)
    assert s["followers"] == 0 and "low used 70% of" in usage.closed_why(s)
    assert "share of 25%; top comes first" in usage.closed_why(s)


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("text, origin, hers", [
    ("please fix the door", HUMAN, True),
    (RELAY, CEO, True),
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
    assert _low(two, monkeypatch)["followers"] == 0
    _get(two, "low", text, origin, queued)
    assert _low(two, monkeypatch)["followers"] == (4 if hers else 0)
    two.say("low", "Working on.")
    assert _low(two, monkeypatch)["followers"] == (4 if hers else 0)  # and it stays so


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
    assert rc == 1 and "chose itself: tidy the docs" in out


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
    assert _run(capsys, "own")[0] != 0
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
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
