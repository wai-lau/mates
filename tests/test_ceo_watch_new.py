"""What the watch must not miss of a chat that is opened, replaced, resumed, compacted or given its
next task while it waits."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json

import pytest

import cli
import watch
from ceo_world import _env, _run, stamp, w  # noqa: F401  (fixtures)
from test_ceo_watch import waiting  # noqa: F401  (fixture)


def _nothing():
    """A minute in which nothing happens."""


@pytest.fixture
def day(w, waiting, monkeypatch):
    """A day in the life of chats: `say` and `start` on the watch's clock, and a watch that has
    already run once."""
    w.chat("old", "First.", since=86400)
    watch._save_seen(watch._merged({}, watch.snapshot(watch.time.time(), {})))

    class Day:
        steps = waiting

        def start(self, folder, said=None, status="idle", **kw):
            now = watch.time.time()
            w.chat(folder, None, status, since=0, **{"startedAt": int(now * 1000), **kw})
            if said:  # from an earlier run of the same conversation
                w.say(folder, said, timestamp=stamp(now - 7200))

        def busy(self, folder, **kw):
            w.chat(folder, None, "busy", since=0, **kw)

        def done(self, folder, text, **kw):
            w.say(folder, text, timestamp=stamp(watch.time.time()))
            w.chat(folder, None, "idle", since=0, **kw)

        def wait(self, capsys, every=30):
            """The lines of the next news, or None when the steps ran out without any."""
            self.steps += [_nothing] * (every + 3)
            self.steps.append(lambda: monkeypatch.setattr(cli, "_claude_pid", lambda: None))
            rc, out, _ = _run(capsys, "watch", "--every", str(every))
            self.steps.clear()
            monkeypatch.setattr(cli, "_claude_pid", lambda: 42)
            return out.splitlines()[1:] if rc == 0 else None

    return Day()


def test_the_first_finished_turn_of_a_chat_opened_while_it_waits_is_news(w, day, capsys):
    started = int((watch.time.time() + 60) * 1000)
    day.steps += [
        lambda: day.start("new", "Old words."),
        *[_nothing] * 3,
        lambda: day.busy("new", startedAt=started),
        *[_nothing] * 70,
        lambda: day.done("new", "The task is done.", startedAt=started),
    ]
    (line,) = day.wait(capsys)
    assert line.endswith("finished a turn: The task is done.") and line.startswith("- new (pid")
    assert day.wait(capsys) is None


def test_the_old_words_of_an_opened_chat_are_no_news(w, day, capsys):
    day.steps.append(lambda: day.start("new", "Old words."))
    assert day.wait(capsys) is None


def test_a_turn_finished_between_two_waits_is_news(w, day, capsys):
    """Opened, given a task and done before the next watch began, or after a /clear."""
    day.start("new", "Old words.")
    w.say("new", "The task is done.", timestamp=stamp(watch.time.time() + 60))
    (line,) = day.wait(capsys)
    assert line.endswith("finished a turn: The task is done.")


def test_a_new_item_of_an_opened_chat_is_news_and_its_old_ones_are_not(w, day, capsys):
    w.doc("new", "## Open\n\n**NEW-1. Old one?**\n")
    day.steps += [
        lambda: day.start("new"),
        *[_nothing] * 3,
        lambda: w.doc("new", "## Open\n\n**NEW-1. Old one?**\n\n**NEW-2. New one?**\n"),
    ]
    (line,) = day.wait(capsys)
    assert "NEW-2 (Open): New one?" in line


def test_an_opened_chat_that_ends_while_it_waits_is_news_once(w, day, capsys):
    day.steps += [
        lambda: day.start("new", sessionId=w.sid("passing"), name="passing"),
        lambda: day.start("new"),
        lambda: w.end("new"),
    ]
    (line,) = day.wait(capsys)
    assert line.startswith("- new (was pid") and line.endswith("has ended")


@pytest.mark.parametrize("gap", [5, 29])
def test_a_finished_turn_stays_news_when_the_next_one_begins(w, day, capsys, gap):
    """Turn after turn with short rests: the wait ends `--every` after the first, all the same."""
    for n in range(8):
        day.steps += [
            lambda n=n: day.done("old", f"Turn {n}."),
            *[_nothing] * gap,
            lambda: day.busy("old"),
            *[_nothing] * 3,
        ]
    (line,) = day.wait(capsys)
    assert line.endswith(f"finished a turn: Turn {30 // (gap + 5)}.")


def test_a_compact_or_a_restart_hides_no_finished_turn(w, day, capsys):
    day.steps += [
        lambda: day.done("old", "Ready."),
        *[_nothing] * 2,
        lambda: day.busy("old"),  # /compact
        lambda: w.end("old"),     # /restart
        lambda: day.start("old"),
    ]
    (line,) = day.wait(capsys)
    assert line.endswith("finished a turn: Ready.")
    assert day.wait(capsys) is None


@pytest.mark.parametrize("after", ["replaced", "ended"])
def test_the_last_turn_of_a_chat_that_is_gone_is_still_told(w, day, capsys, after):
    day.steps += [
        lambda: day.done("old", "Ready."),
        *[_nothing] * 2,
        (lambda: day.start("old", sessionId=w.sid("next"))) if after == "replaced"
        else (lambda: w.end("old")),
    ]
    lines = day.wait(capsys)
    assert lines[0].endswith("finished a turn: Ready.") and "was pid" in lines[0]
    assert [x.endswith("has ended") for x in lines[1:]] == [True] * (after == "ended")
    assert day.wait(capsys) is None


def test_a_held_turn_that_the_envoy_has_read_since_is_let_go(w, day, capsys):
    day.steps += [
        lambda: day.done("old", "Ready."),
        *[_nothing] * 2,
        lambda: _run(capsys, "chats"),
        lambda: day.busy("old"),
    ]
    assert day.wait(capsys) is None


def test_an_older_held_turn_does_not_come_back_after_a_newer_one_was_read(w, day, capsys):
    def read_and_busy():
        day.done("old", "Newer.")
        w.chat("old", None, since=60)
        _run(capsys, "chats")
        day.busy("old")

    day.steps += [lambda: day.done("old", "Older."), *[_nothing] * 2, read_and_busy]
    assert day.wait(capsys) is None


def test_an_item_written_just_before_a_chat_is_replaced_is_news(w, day, capsys):
    def item_and_clear():
        w.doc("old", "## Open\n\n**OLD-1. Pick one?**\n")
        day.start("old", sessionId=w.sid("next"))

    day.steps.append(item_and_clear)
    (line,) = day.wait(capsys)
    assert "OLD-1 (Open): Pick one?" in line


def test_a_turn_told_while_the_chat_restarts_is_not_told_again(w, day, capsys):
    day.steps += [lambda: day.done("old", "Ready."), *[_nothing] * 30, lambda: w.end("old")]
    (line,) = day.wait(capsys)
    assert line.endswith("finished a turn: Ready.") and "was pid" in line
    day.start("old")
    assert day.wait(capsys) is None


def test_the_first_watch_ever_takes_everything_as_read(w, day, capsys):
    watch._file("ceo-seen.json").unlink()
    day.start("new", "Old words.", startedAt=0)
    assert day.wait(capsys) is None and len(watch._load_seen()) == 2


def test_open_notes_the_chat_before_it_gets_a_task(w, day, monkeypatch, capsys):
    (w.src / "new").mkdir()
    monkeypatch.setenv("TMUX_PANE", "%1")
    monkeypatch.setattr(watch.chats.layout, "_tmux", lambda *a: type(
        "R", (), {"returncode": 0, "stdout": "main\n", "stderr": ""}))

    def start(path, tab):
        day.start("new")
        return "3", json.loads((w.home / ".claude/sessions/new.json").read_text()), True, False

    monkeypatch.setattr(watch.chats, "start", start)
    assert _run(capsys, "open", "new")[0] == 0
    w.doc("new", "## Open\n\n**NEW-1. New one?**\n")
    (line,) = day.wait(capsys)
    assert "NEW-1 (Open): New one?" in line
