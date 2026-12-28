"""The CEO's one wait for news from the chats (mates watch)."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import os
import time
import uuid

import pytest

import cli
import pie
import usage
import watch
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)


def _seen(w):
    return watch._merged({}, watch.snapshot(time.time(), {}))


def _news(w, seen, over=()):
    now = time.time()
    return watch.news(seen, watch.snapshot(now, {}), now, over)


def test_a_finished_turn_and_a_new_item_are_news_once(w):
    w.chat("alpha", "First.")
    seen = _seen(w)
    assert _news(w, seen) == []
    w.say("alpha", "Second.")
    w.doc("alpha", "## Open\n\n**1. Pick one?**\n")
    lines = [x for _, x in _news(w, seen)]
    assert (
        len(lines) == 2
        and lines[0].endswith("finished a turn: Second.")
        and "1 (Open): Pick one?" in lines[1]
    )
    assert _news(w, _seen(w)) == []


def test_an_item_that_only_gets_a_number_is_no_news(w):
    w.chat("alpha")
    w.doc("alpha", "## Open\n\n**1. Pick one?**\n\n**NEW. And this?**\n")
    seen = _seen(w)
    w.doc("alpha", "## Open\n\n**SOX-1. Pick one?**\n\n**SOX-2. And this?**\n")
    assert _news(w, seen) == []
    w.doc("alpha", "## Open\n\n**SOX-1. Pick one?**\n\n**SOX-3. A third?**\n")
    (line,) = [x for _, x in _news(w, seen)]
    assert line.endswith(" SOX-3 (Open): A third?")


def test_items_saved_before_they_showed_a_number_are_no_news(w):
    w.chat("alpha")
    w.doc("alpha", "## Open\n\n**SOX-1. Pick one?**\n")
    seen = _seen(w)
    for c in seen.values():
        c["items"] = ["Open: Pick one?"]  # as mates watch saved them until 2026-12-26
    assert _news(w, seen) == []


def test_a_chat_in_mid_turn_is_no_news_and_keeps_its_last_words(w):
    w.chat("alpha", "First.")
    seen = _seen(w)
    w.chat("alpha", "Half way", "busy")
    snap = watch.snapshot(time.time(), {})
    assert watch.news(seen, snap, time.time()) == []
    sid = next(iter(seen))
    assert watch._merged(seen, snap)[sid]["said"] == seen[sid]["said"] is not None


def test_a_question_on_screen_is_urgent_after_a_minute(w):
    w.chat("alpha")
    seen = _seen(w)
    w.chat("alpha", None, "waiting", since=5)
    assert _news(w, seen) == []
    w.chat("alpha", None, "waiting", since=90)
    assert [(u, "WAITING FOR WAI" in x) for u, x in _news(w, seen)] == [(True, True)]
    assert _news(w, _seen(w)) == []


def test_a_long_silent_turn_is_perhaps_stuck(w):
    w.chat("alpha", "Go.", "busy")
    seen = _seen(w)
    p = w.say("alpha")
    os.utime(p, (time.time() - 3600,) * 2)
    assert "perhaps stuck" in _news(w, seen)[0][1]


def test_a_restart_is_not_an_end(w):
    w.chat("alpha")
    w.chat("beta")
    seen, gone = _seen(w), {}
    w.end("alpha")
    snap = watch.snapshot(time.time(), {})
    assert watch.ended(seen, snap, 1000, gone) == [] and len(gone) == 1
    over = watch.ended(seen, snap, 1000 + watch.GONE_S, gone)
    assert len(over) == 1 and "alpha" in _news(w, seen, over)[0][1] and _news(w, seen, over)[0][0]
    w.chat("alpha")
    assert watch.ended(seen, watch.snapshot(time.time(), {}), 2000, gone) == [] and gone == {}


@pytest.fixture
def waiting(w, monkeypatch):
    """A watch whose sleeps run `steps` in turn, on a clock that moves a minute a sleep."""
    steps, clock = [], [time.time()]
    monkeypatch.setenv("MATES_CEO", "1")
    monkeypatch.setattr(cli, "_claude_pid", lambda: 42)

    def sleep(seconds):
        if seconds < watch.POLL_S:  # subprocess waiting for a command that the watch runs
            return
        clock[0] += 60
        assert steps, "the watch did not end"
        steps.pop(0)()

    monkeypatch.setattr(watch.time, "sleep", sleep)
    monkeypatch.setattr(watch.time, "time", lambda: clock[0])
    return steps


def test_the_watch_gathers_news_then_ends_and_does_not_repeat_it(w, waiting, capsys):
    w.chat("alpha", "First.")
    waiting += [
        lambda: w.say("alpha", "Second."),
        *[lambda: None] * 9,
        lambda: w.say("alpha", "Third."),
        lambda: None,
    ]
    rc, out, _ = _run(capsys, "watch", "--every", "10")
    assert rc == 0 and "finished a turn: Third." in out and len(waiting) <= 1
    waiting[:] = [lambda: None, lambda: w.end("alpha"), lambda: None, lambda: None, lambda: None]
    rc, out, _ = _run(capsys, "watch")
    assert rc == 0 and "has ended" in out and "Third" not in out


def test_own_work_that_should_give_way_is_news_once_in_a_while(w, waiting, monkeypatch, capsys):
    for f in ("top", "low"):
        w.chat(f, status="busy")
    w.plan(ladder=["app:users"], pie=[("top", 3), ("low", 1)])
    monkeypatch.setattr(pie, "spent", lambda now=None: {
        pie.Slice(str(w.src / "top")): 3, pie.Slice(str(w.src / "low")): 7})
    monkeypatch.setattr(usage, "STALE_S", 1e9)  # the clock here runs ahead of the usage file's
    assert watch._own_work(watch.time.time()) == {}  # what Wai asked for may go over
    w.own("top")
    w.own("low", "tidy the docs")
    waiting += [lambda: None] * 11
    rc, out, _ = _run(capsys, "watch")
    assert rc == 0 and "is over its share: low used 70%" in out
    assert "It chose this itself: tidy the docs" in out
    now = watch.time.time()
    assert watch._own_work(now) == {} and len(watch._own_work(now + watch.OVER_AGAIN_S)) == 1
    w.usage(used=60)
    (one, two) = watch._own_work(now).values()  # both go on past the pace line
    assert "should stop" in one and "should stop" in two


def test_a_claimed_step_of_the_ladder_is_news_once_with_its_event(w, waiting, capsys):
    w.chat("app", status="busy")
    w.plan(ladder=["app:users"], pie=[("app:docs", 1)])
    w.own("app", "fix the login", "users", "ERROR login: 500 for every user")
    waiting += [lambda: None] * 11
    rc, out, _ = _run(capsys, "watch")
    assert rc == 0 and "app:users" in out and "ERROR login: 500 for every user" in out
    assert watch._own_work(watch.time.time() + watch.OVER_AGAIN_S) == {}


def test_the_overview_counts_as_read_for_the_ceo_only(w, monkeypatch, capsys):
    w.chat("alpha")
    _run(capsys, "chats")
    assert watch._load_seen() == {}
    monkeypatch.setenv("MATES_CEO", "1")
    _run(capsys, "chats")
    assert len(watch._load_seen()) == 1


def _overview(capsys, *names):
    assert _run(capsys, "chats", *names)[0] == 0


def test_the_overview_leaves_what_waits_on_her_to_the_watch(w, monkeypatch, capsys):
    monkeypatch.setenv("MATES_CEO", "1")
    w.chat("alpha", "First.")
    w.chat("beta", "First.")
    w.doc("alpha", "## Open\n\n**SOX-1. Old one?**\n")
    _overview(capsys)
    w.say("alpha", "Second.")
    w.doc("alpha", "## Open\n\n**SOX-1. Old one?**\n\n**SOX-2. New one?**\n")
    w.chat("beta", None, "waiting", since=90)
    for _ in range(2):  # however often she is shown them
        _overview(capsys)
        lines = [x for _, x in _news(w, watch._load_seen())]
        assert len(lines) == 2 and "SOX-2 (Open): New one?" in lines[0]
        assert "WAITING FOR WAI" in lines[1]
    watch._save_seen(_seen(w))  # the watch told them
    _overview(capsys)
    assert _news(w, watch._load_seen()) == []


def test_a_chat_first_met_in_the_overview_still_waits_for_her(w, monkeypatch, capsys):
    monkeypatch.setenv("MATES_CEO", "1")
    w.chat("alpha", None, "waiting", since=90)
    _overview(capsys)
    ((urgent, line),) = _news(w, watch._load_seen())
    assert urgent and "WAITING FOR WAI" in line


def test_the_overview_of_one_chat_reads_only_that_one(w, monkeypatch, capsys):
    monkeypatch.setenv("MATES_CEO", "1")
    w.chat("alpha", "First.", name="Sound Box")
    w.chat("deep/beta", "First.")
    _overview(capsys)
    w.say("alpha", "Second.")
    w.say("deep/beta", "Second.")
    for name in ("sound", "ALPHA"):
        out = _run(capsys, "chats", name)[1]
        assert "1 of the chats" in out and "Sound Box" in out and "beta" not in out
    (line,) = [x for _, x in _news(w, watch._load_seen())]
    assert line.startswith("beta ")
    w.chat("alpha2", "First.", name="Sound")
    assert "Sound Box" not in _run(capsys, "chats", "sound")[1]  # a whole name goes first
    w.end("alpha2")
    rc, _, err = _run(capsys, "chats", "gamma")
    assert rc == 2 and "no chat in" in err and "'gamma'" in err


def test_no_watch_outlives_its_claude_or_a_newer_watch(w, waiting, monkeypatch, capsys):
    w.chat("alpha")
    waiting.append(lambda: watch._file("ceo-watch.pid").write_text("1"))
    rc, out, _ = _run(capsys, "watch")
    assert rc == 1 and "newer" in out
    waiting.append(lambda: monkeypatch.setattr(cli, "_claude_pid", lambda: None))
    assert _run(capsys, "watch")[0] == 1
    monkeypatch.delenv("MATES_CEO")
    assert _run(capsys, "watch")[0] == 2


def _ran(w, folder, name, args="", kind="user"):
    """A local command typed in the chat, as Claude Code writes it: it starts no turn."""
    said = (f"<command-name>{name}</command-name>\n            <command-message>{name[1:]}"
            f"</command-message>\n            <command-args>{args}</command-args>")
    row = {"type": kind, "uuid": str(uuid.uuid4()), "timestamp": "2026-12-27T01:03:24.240Z"}
    row |= {"content": said} if kind == "system" else {"message": {"content": said}}
    out = {**row, "uuid": str(uuid.uuid4()),
           "message": {"content": "<local-command-stdout>Added</local-command-stdout>"}}
    with open(w.say(folder), "a") as f:
        f.write(json.dumps(row) + "\n" + json.dumps(out) + "\n")


@pytest.mark.parametrize("kind", ["user", "system"])
def test_a_local_command_she_ran_after_the_last_reply_is_news_once(w, capsys, kind):
    w.chat("alpha", "Please add the folder.")
    seen = _seen(w)
    _ran(w, "alpha", "/add-dir", "~/secret-place", kind)
    ((urgent, line),) = _news(w, seen)
    assert not urgent and line.startswith("Wai ran /add-dir in alpha")
    assert "tell it to go on" in line
    assert _news(w, _seen(w)) == []
    out = _run(capsys, "chats")[1]
    assert "Wai ran /add-dir in it" in out and "secret-place" not in out
    w.say("alpha", "Thanks, going on.")
    assert "Wai ran" not in _run(capsys, "chats")[1]


def test_no_chat_waits_for_a_compact(w):
    w.chat("alpha", "Done.")
    seen = _seen(w)
    _ran(w, "alpha", "/compact", "[mates, idle for 50 minutes] Keep: each open task")
    assert _news(w, seen) == []
