"""Who goes first when it was not Wai who asked (pie.py): the ladder's steps in order, each filled
only by an event from outside the chats; then the pie, by weight and under the pace line."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import time

import pytest

import cli
import ownwork
import panes
import pie
import priority
import roomguard
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_ceo_priority import _slots

EVENT = "2026-12-26 19:00 ERROR 502 on /play for 3 users"
SAVE = ["--ladder", "app:users", "game:players", "--pie", "app:bugs=6", "tools=3", "game:new=1",
        "--asked-only", "notes", "--note", "her words"]


@pytest.fixture
def four(w, monkeypatch):
    """Four working chats, all on what Wai asked for; the saved plan has all but `misc`."""
    for f in ("app", "game", "tools", "notes", "misc"):
        w.chat(f, status="busy")
    w.plan(["app:users", "game:players"], [("app:bugs", 6), ("tools", 3), ("game:new", 1)],
           ["notes"])
    monkeypatch.setattr(panes, "_records", lambda: [])
    return w


def _spent(monkeypatch, w, **dollars):
    names = {"bugs": ("app", "bugs"), "tools": ("tools", ""), "new": ("game", "new")}
    monkeypatch.setattr(pie, "spent", lambda now=None: {
        pie.Slice(str(w.src / names[k][0]), names[k][1]): v for k, v in dollars.items()})


# --- saving it ------------------------------------------------------------------------------

def test_only_the_ceo_or_the_owners_shell_sets_it_with_her_words(four, monkeypatch, capsys):
    pie.path().unlink()
    monkeypatch.setenv("CLAUDECODE", "1")
    rc, _, err = _run(capsys, "priority", *SAVE)
    assert rc == 2 and "only The Envoy" in err and not pie.path().exists()
    monkeypatch.setenv("MATES_CEO", "1")
    assert _run(capsys, "priority", *SAVE[:-2])[0] == 2  # her words are needed
    rc, out, _ = _run(capsys, "priority", *SAVE)
    order = ["1. what Wai asks for", "2. app:users", "3. game:players", "4. the pie",
             "app:bugs 60%", "tools 30%", "game:new 10%", "Only what Wai asks for: notes"]
    assert rc == 0 and [out.index(x) for x in order] == sorted(out.index(x) for x in order)
    p = pie.plan()
    assert [pie.label(s) for s in p.ladder] == ["app:users", "game:players"]
    assert {pie.label(s): n for s, n in p.pie.items()} == {"app:bugs": 6, "tools": 3, "game:new": 1}
    assert p.asked == (str(four.src / "notes"),) and "# her words\n" in pie.path().read_text()
    assert _run(capsys, "priority", "--clear")[0] == 0 and not pie.plan().slices


@pytest.mark.parametrize("bad", [
    ["--pie", "app"], ["--pie", "app=0"], ["--pie", "app=x"], ["--pie", "app=101"],
    ["--pie", "nowhere=1"], ["--pie", "app:Bugs=1"], ["--ladder", "app:users"],
    ["--pie", "app=1", "app:bugs=1"], ["--pie", "app:bugs=1", "app:bugs=2"],
    ["--ladder", "app:bugs", "--pie", "app:bugs=1"], ["--pie", "app=1", "--asked-only", "app"],
])
def test_an_unclear_set_changes_nothing(four, capsys, bad):
    before = pie.path().read_text()
    assert _run(capsys, "priority", *bad, "--note", "x")[0] == 2
    assert pie.path().read_text() == before


def test_short_names_old_ones_too_stand_for_their_folders(four, capsys):
    (four.home / ".claude" / "issue-keys.json").write_text(json.dumps({
        "NEW": {"dir": str(four.src / "app"), "last": 1, "was": ["OLD"]}}))
    rc, out, _ = _run(capsys, "priority", "--pie", "OLD:bugs=1", "tools=1", "--note", "x")
    assert rc == 0 and "NEW:bugs 50%" in out
    assert pie.Slice(str(four.src / "app"), "bugs") in pie.plan().pie


def test_a_project_inside_another_has_its_own_slices(w):
    for f in ("web", "web/apps/game"):
        w.chat(f)
    w.plan(pie=[("web:fixes", 1), ("web/apps/game", 1)])
    inner, outer = str(w.src / "web/apps/game"), str(w.src / "web")
    assert pie.pick(inner, pie.plan())[0] == pie.Slice(inner)
    assert pie.pick(outer, pie.plan())[0] == pie.Slice(outer, "fixes")


# --- the ladder -----------------------------------------------------------------------------

def test_a_step_needs_an_event_and_an_own_idea_goes_to_the_pie(four, monkeypatch, capsys):
    four.at("app", monkeypatch)
    rc, out, _ = _run(capsys, "own", "look for slow pages")
    assert rc == 0 and "(app:bugs)" in out
    assert _run(capsys, "own", "look for slow pages", "--slice", "users")[0] == 1
    assert _run(capsys, "own", "fix it", "--event", "crash")[0] == 2  # nothing to check
    rc, out, _ = _run(capsys, "own", "fix the 502", "--event", EVENT)
    assert rc == 0 and "app:users" in out and "step of the ladder" in out
    monkeypatch.setattr(priority, "cpu_by_chat", lambda recs: {})
    for cmd in ("chats", "priority"):
        assert EVENT in _run(capsys, cmd)[1]
    _run(capsys, "own", "--done")
    assert "2. app:users, once something outside the chats calls for it; empty" in \
        _run(capsys, "priority")[1]


def test_a_project_without_a_step_cannot_claim_one(four, monkeypatch, capsys):
    four.at("tools", monkeypatch)
    rc, _, err = _run(capsys, "own", "fix it", "--event", EVENT)
    assert rc == 1 and "no step on the ladder" in err


def test_the_pace_line_stops_the_pie_and_not_the_ladder(four, monkeypatch, capsys):
    four.usage(used=60)
    four.at("app", monkeypatch)
    rc, _, err = _run(capsys, "own", "tidy the docs")
    assert rc == 1 and "do not start this" in err and "pace line" in err
    assert ownwork.mine(str(four.src / "app")) is None
    assert _run(capsys, "own", "fix the 502", "--event", EVENT)[0] == 0
    assert _slots(monkeypatch, four.src / "app", 9, [])["stop"] is None


def test_work_that_is_going_on_stops_at_the_pace_line(four, monkeypatch, capsys):
    four.at("tools", monkeypatch)
    _run(capsys, "own", "tidy the docs")
    assert _slots(monkeypatch, four.src / "tools", 9)["stop"] is None
    four.usage(used=60)
    s = _slots(monkeypatch, four.src / "tools", 9)
    assert s["followers"] == 0 and "pace line" in s["stop"]
    rc, out, _ = _run(capsys, "followers")
    assert rc == 1 and "may not go on now" in out and "keep working" not in out
    four.usage(used=45, days=0.5)  # day 1 of a week has no followers, so no such work either
    assert "day 1" in _slots(monkeypatch, four.src / "tools", 9)["stop"]


def test_an_event_is_named_again_after_some_hours(four, monkeypatch):
    four.own("app", "fix the 502", "users", EVENT)
    root, now = str(four.src / "app"), time.time()
    four.at("app", monkeypatch)
    work = ownwork.mine(root)
    assert pie.place(work, root, now)[1] is None
    assert "name what you see of it now" in pie.place(work, root, now + pie.STEP_S + 60)[1]


def test_a_slot_is_kept_for_her_work_then_the_ladder_then_the_slice_whose_turn_it_is(
        four, monkeypatch):
    _spent(monkeypatch, four, bugs=1, tools=8, new=1)

    def kept(folder):
        four.at(folder, monkeypatch)
        return _slots(monkeypatch, four.src / folder, 9)["kept"]

    four.own("app", "fix the 502", "users", EVENT)
    four.own("game", "fix the crash", "players", EVENT)
    four.own("tools", "tidy")
    assert kept("tools") == ["misc", "notes", "app", "game"]
    assert kept("game") == ["misc", "notes", "app"]
    assert kept("app") == ["misc", "notes"]
    four.own("app", "small fixes", "bugs")
    four.own("game", "new idea", "new")
    assert kept("tools") == ["misc", "notes"]  # nobody on the pie has asked
    for f in ("app", "game", "tools"):
        ownwork.asks(four.sid(f))
    assert kept("tools") == ["misc", "notes", "app", "game"]  # tools used most for its weight
    assert kept("app") == ["misc", "notes"]
    assert _slots(monkeypatch, four.src / "app", 9, [four.src / "misc"])["kept"] == ["notes"]


# --- the pie --------------------------------------------------------------------------------

def test_a_project_for_her_requests_only_starts_nothing_itself(four, monkeypatch, capsys):
    for folder, why in (("notes", "in notes Wai wants only what she asks for"),
                        ("misc", "misc has no slice of the pie")):
        four.at(folder, monkeypatch)
        rc, _, err = _run(capsys, "own", "tidy")
        assert rc == 1 and why in err
        four.own(folder, "tidy")  # begun before the plan was saved
        assert why in _slots(monkeypatch, four.src / folder, 9)["stop"]
        ownwork.done(four.sid(folder))


def test_an_unused_slice_goes_to_the_others_by_weight(four, monkeypatch):
    _spent(monkeypatch, four, bugs=0, tools=75, new=25)
    assert {pie.label(s): v for s, v in pie.standing().items()} == {
        "app:bugs": (0, 60), "tools": (75, 30), "game:new": (25, 10)}
    assert [pie.label(s) for s in pie.by_turn(pie.standing())] == ["app:bugs", "game:new", "tools"]
    tools, new = pie.Slice(str(four.src / "tools")), pie.Slice(str(four.src / "game"), "new")
    # app:bugs wants nothing: tools has 75% of the two and used 75%
    assert pie.standing({tools, new}) == {tools: (75, 75), new: (25, 25)}


def test_a_share_counts_only_what_the_slice_used_itself(four, monkeypatch, capsys):
    now = time.time()

    def reply(folder, at, mid, sub=None):
        talk = four.say(folder)
        f = talk if sub is None else talk.with_suffix("") / "subagents" / f"{sub}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a") as out:
            out.write(json.dumps({
                "type": "assistant",
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.5Z", time.gmtime(at)),
                "message": {"id": mid, "model": "claude-opus-5-6", "content": [],
                            "usage": {"output_tokens": 1_000_000}}}) + "\n")

    def at(t):
        monkeypatch.setattr(ownwork.time, "time", lambda: t)

    reply("tools", now - 5000, "hers")
    at(now - 4000)
    four.own("tools", "tidy")
    reply("tools", now - 3000, "own")
    reply("tools", now - 3000, "own")
    reply("tools", now - 3000, "helper", sub="agent-1")
    with open(four.say("tools"), "a") as f:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 2000))
        f.write(json.dumps({"type": "user", "origin": {"kind": "human"}, "timestamp": stamp,
                            "message": {"content": "fix the door"}}) + "\n")
    reply("tools", now - 1000, "hers again")
    at(now - 500)
    four.own("game", "new idea", "new")
    reply("game", now - 100, "still on")
    at(now)
    assert {pie.label(s): round(v) for s, v in pie.spent().items()} == {"tools": 40, "game:new": 20}
    at(now + 86400 - 200)  # a day on, only the newest reply is within the last day
    assert {pie.label(s): round(v) for s, v in pie.spent().items() if v} == {"game:new": 20}


def test_qwen_gets_no_new_task_for_work_that_should_wait(four, monkeypatch, capsys):
    root = str(four.src / "tools")
    four.at("tools", monkeypatch)
    monkeypatch.setattr(cli.loadguard, "load_refusal", lambda: None)
    monkeypatch.setattr(cli.loadguard, "qwen_always", lambda root: False)
    _spent(monkeypatch, four, tools=9, new=1)
    four.own("game", "new idea", "new")
    four.own("tools", "tidy")
    note = four.src / "game" / "wt" / ".mates" / "done.md"
    note.parent.mkdir(parents=True)
    busy = [(str(four.src / "game"), {"n": 1, "worktree": str(note.parents[1])})]
    monkeypatch.setattr(cli, "_open_tasks", lambda: busy)
    with pytest.raises(SystemExit):
        roomguard.load_guard(root, None, "send")
    err = capsys.readouterr().err
    assert "tools used 90%" in err and "its share is 75%; game:new comes first" in err
    for used in ({"tools": 75, "new": 25}, {"tools": 60, "new": 40}):
        _spent(monkeypatch, four, **used)
        roomguard.load_guard(root, None, "send")  # not over its share of the two
    _spent(monkeypatch, four, tools=9, new=1)
    for name in ("done.md", "question.md"):
        note.with_name(name).write_text("x")
        roomguard.load_guard(root, None, "send")  # Qwen is done there: the model is free
        note.with_name(name).unlink()
    busy[:] = [(root, busy[0][1])]
    _spent(monkeypatch, four, tools=2.76)  # as a share of itself 100.00000000000001%
    roomguard.load_guard(root, None, "send")  # nobody else wants the model
    busy[:] = [(str(four.src / "misc"), busy[0][1])]
    _spent(monkeypatch, four, tools=9, new=1)
    roomguard.load_guard(root, None, "send")  # game is at work, but not with Qwen
    busy += [(str(four.src / f), busy[0][1]) for f in ("game", "app")]
    four.own("app", "small fixes", "bugs")
    _spent(monkeypatch, four, tools=29, new=20, bugs=51)
    roomguard.load_guard(root, None, "send")  # under its share, though app:bugs is further under
    _spent(monkeypatch, four, tools=9, new=1)
    four.usage(used=60)
    capsys.readouterr()
    with pytest.raises(SystemExit):
        roomguard.load_guard(root, None, "add")
    assert "pace line" in capsys.readouterr().err
    roomguard.load_guard(root, None, "answer")  # an open task gets its answer
    ownwork.done(four.sid("tools"))
    roomguard.load_guard(root, None, "send")


def test_a_step_of_the_ladder_gets_qwen_whatever_the_shares(four, monkeypatch):
    four.own("app", "fix the 502", "users", EVENT)
    four.own("game", "new idea", "new")
    four.at("app", monkeypatch)
    monkeypatch.setattr(pie, "_qwen_at", lambda: [str(four.src / "game")])
    _spent(monkeypatch, four, bugs=9, new=1)
    assert pie.refusal(str(four.src / "app")) is None
    monkeypatch.setattr(pie, "STEP_S", -1)
    assert "name what you see of it now" in pie.refusal(str(four.src / "app"))
