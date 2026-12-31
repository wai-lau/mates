"""Room for work from the pie (room.py): the CEO's watch says so while no chat is on any, or while
the machine sits idle and Wai is away; and it says nothing in every other case."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import time

import pytest

import cli  # noqa: F401  (first: the command modules import it back)
import loadguard
import pie
import room
import usage
import watch
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_ceo_watch import waiting  # noqa: F401  (fixture)

NOW = time.time()


@pytest.fixture
def quiet(w, tmp_path, monkeypatch):
    """Three idle chats with a slice each on an idle machine; the owner typed nothing."""
    for f in ("app", "game", "tools"):
        w.chat(f)
    w.plan(["app:users"], [("app:bugs", 6), ("tools", 3), ("game", 1)], ["notes"])
    w.card = [1, 13000]
    monkeypatch.setattr(loadguard, "display_busy_pct", lambda: w.card[0])
    monkeypatch.setattr(loadguard, "display_free_mib", lambda: w.card[1])
    monkeypatch.setattr(loadguard, "PROC", tmp_path / "proc")
    (tmp_path / "proc").mkdir()

    def cpu(busy, idle):
        (tmp_path / "proc" / "stat").write_text(f"cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\ncpu0 1 1\n")

    w.cpu = cpu
    cpu(100, 100)
    return w


def _typed(w, folder, ago, text="fix the door", origin=None, after=0):
    row = {"type": "user", "origin": origin or {"kind": "human"}, "message": {"content": text},
           "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.0Z", time.gmtime(NOW - ago))}
    with open(w.say(folder), "a") as f:
        f.write(json.dumps(row) + "\n" + (json.dumps({"filler": "x" * 1000}) + "\n") * after)


def test_room_with_nobody_at_work_names_whose_turn_it_is(quiet):
    (line,) = room.news(NOW).values()
    assert "no chat is on any" in line and "display card (1% in use, 13 GB free)" in line
    assert "Whose turn it is: app:bugs, then tools, then game" in line and "users" not in line
    quiet.chat("app", status="busy")  # on something she asked for
    assert "Whose turn it is: tools, then game" in room.news(NOW)["room"]
    quiet.chat("app", status="shell")  # only a job of its runs: it can take more
    assert "Whose turn it is: app:bugs" in room.news(NOW)["room"]


@pytest.mark.parametrize("ago, there", [(60, True), (room.AWAY_S - 60, True),
                                        (room.AWAY_S + 60, False)])
@pytest.mark.parametrize("folder", ["tools", "."])  # also in the CEO's own chat
def test_only_an_unused_pie_is_news_while_she_types_somewhere(quiet, folder, ago, there):
    if folder == ".":
        quiet.chat(".")
    _typed(quiet, folder, ago, after=3000)  # with 3 MB written since
    assert list(room.news(NOW)) == ["room"]
    quiet.chat("game", status="busy")
    quiet.own("game", "tidy the docs")
    assert (room.news(NOW) == {}) is there


def test_what_others_write_does_not_make_her_present(quiet):
    _typed(quiet, "tools", 60, "[mates retro] changed")
    _typed(quiet, "tools", 60, "her words, wai_said.py", {"kind": "peer", "name": "CEO"})
    assert room.away(NOW)
    quiet.config("private", f"{quiet.src}/tools\n")
    _typed(quiet, "tools", 60)
    assert room.away(NOW)  # a private chat is not read


def test_nothing_is_said_past_the_pace_line_or_with_nothing_to_hand_out(quiet):
    quiet.usage(used=60)
    assert room.news(NOW) == {}
    quiet.usage()
    for f in ("app", "game", "tools"):
        quiet.chat(f, status="busy")
    assert room.news(NOW) == {}
    for f in ("app", "game", "tools"):
        quiet.chat(f)
    assert room.news(NOW)
    pie.path().unlink()
    assert room.news(NOW) == {}


def test_an_idle_machine_is_news_also_while_a_chat_is_on_such_work(quiet):
    quiet.chat("tools", status="busy")
    quiet.own("tools", "tidy the docs")
    (line,) = room.news(NOW).items()
    assert line[0] == "idle" and "while tools does work of its own" in line[1]
    quiet.card[0] = 60
    assert room.news(NOW) == {}  # the card is in use and the CPU not known yet
    quiet.cpu(100 + 30, 100 + 70)
    assert "the CPU (30% in use)" in room.news(NOW + 600)["idle"]
    quiet.cpu(130 + 80, 170 + 20)
    assert room.news(NOW + 1200) == {}
    quiet.card[:] = [1, 1000]  # nothing runs on it, yet its memory is taken
    quiet.cpu(210 + 80, 190 + 20)
    assert room.news(NOW + 1800) == {}


def test_the_cpu_average_needs_two_looks_at_the_same_boot(quiet):
    assert room.cpu_used(NOW) is None
    assert room.cpu_used(NOW + 5) is None
    quiet.cpu(150, 150)
    assert room.cpu_used(NOW + 600) == 50
    quiet.cpu(160, 240)
    assert room.cpu_used(NOW + 600 + 7200) is None  # too long ago
    quiet.cpu(10, 10)
    assert room.cpu_used(NOW + 600 + 7800) is None  # it has restarted


def test_the_watch_says_it_once_an_hour(quiet, waiting, monkeypatch, capsys):
    monkeypatch.setattr(usage, "STALE_S", 1e9)  # the clock here runs ahead of the usage file's
    waiting += [lambda: None] * 11
    rc, out, _ = _run(capsys, "watch")
    assert rc == 0 and "There is room for work from the pie" in out
    now = watch.time.time()
    assert watch._own_work(now + 1800) == {}
    assert list(watch._own_work(now + watch.ROOM_AGAIN_S)) == ["room"]
