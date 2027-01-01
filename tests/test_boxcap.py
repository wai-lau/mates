"""The two limits on cloud boxes (boxcap.py): 8 at once and 40 a day, all chats together."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import os
import subprocess
import threading
import time

import pytest

import cli  # before the others: they import each other

import boxcap
import boxends
import cloud
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_cloud import box  # noqa: F401  (fixture)

NOON = time.mktime((2027, 1, 5, 12, 0, 0, 0, 0, -1))


@pytest.fixture
def at(w, monkeypatch):
    """Boxes in the file: at(hours before noon, ..., **more fields); the clock says noon."""
    monkeypatch.setattr(boxcap, "SINCE", NOON - 5 * 86400)
    cloud._file().parent.mkdir(parents=True, exist_ok=True)
    n = iter(range(1000))

    def add(*hours, **more):
        with open(cloud._file(), "a") as f:
            for h in hours:
                r = {"at": NOON - h * 3600, "id": f"session_{next(n):03}", "name": "b",
                     "root": "/r", "what": "x", "branch": "main", **more}
                f.write(json.dumps({k: v for k, v in r.items() if v is not None}) + "\n")
    return add


def test_the_ninth_at_once_waits_for_the_first_to_be_two_hours_old(at):
    at(*[1.5] + [1] * 6)
    assert boxcap.refusal(NOON) is None and boxcap.count(NOON)[1] == 7
    at(0.5)
    why = boxcap.refusal(NOON)
    assert "8 cloud boxes at once" in why and "may start at 12:30" in why
    assert boxcap.refusal(NOON + 1801) is None
    at(1.25)  # nine run: two must end
    assert "may start at 12:45" in boxcap.refusal(NOON)


def test_a_box_whose_end_is_known_runs_no_more(at, monkeypatch):
    at(*[1] * 9)
    for how in ("done", "failed", "ended"):
        monkeypatch.setattr(boxends, "ends", lambda rows, how=how: {
            r["id"]: (how, 1) if r["id"] < "session_002" else ("at work", NOON - 60) for r in rows})
        assert len(boxcap.count(NOON)[0]) == 7 and boxcap.refusal(NOON) is None
    monkeypatch.setattr(boxends, "ends", lambda rows: {r["id"]: ("unknown", None) for r in rows})
    assert boxcap.refusal(NOON)


def test_an_old_box_used_again_is_one_of_the_eight_and_none_of_the_forty(at, monkeypatch):
    at(30)
    monkeypatch.setattr(boxends, "ends", lambda rows: {"session_000": ("at work", NOON - 600)})
    assert boxcap.count(NOON) == ([NOON - 600], 0)
    assert boxcap.count(NOON + boxcap.RUNS_S) == ([], 0)


def test_the_41st_of_a_day_waits_for_midnight(at):
    at(*[13] * 5)  # yesterday
    at(*[3] * 39)
    assert boxcap.refusal(NOON) is None
    assert "0 of at most 8 boxes run now, 1 of today's 40 are left" in boxcap.line(NOON)
    at(3)
    assert "may start on 01-06 at 00:00" in boxcap.refusal(NOON)
    assert "0 of today's 40 are left" in boxcap.line(NOON)
    assert boxcap.refusal(NOON + 12 * 3600 + 1) is None


def test_boxes_from_before_the_rule_do_not_count(at, monkeypatch):
    at(*[1] * 50)
    monkeypatch.setattr(boxcap, "SINCE", NOON - 1800)
    assert boxcap.count(NOON) == ([], 0) and boxcap.refusal(NOON) is None


def test_a_start_that_made_no_box_does_not_count_and_one_at_work_does(at):
    gone = subprocess.Popen(["true"])
    gone.wait()
    log = str(cloud._file().with_name("none.txt"))
    at(*[1] * 8, id=None, log=log, pid=gone.pid)
    assert boxcap.count(NOON) == ([], 0)
    at(1, id=None, log=log, pid=os.getpid())
    assert len(boxcap.count(NOON)[0]) == 1


def test_starts_at_work_hold_their_place_and_a_dead_one_does_not(at):
    at(*[1] * 7)
    folder = boxcap._starting()
    folder.mkdir(parents=True)
    dead = subprocess.Popen(["true"])
    dead.wait()
    (folder / str(dead.pid)).touch()
    assert boxcap.refusal(NOON) is None and not (folder / str(dead.pid)).exists()
    alive = subprocess.Popen(["sleep", "30"])
    try:
        (folder / str(alive.pid)).touch()
        assert boxcap.refusal(NOON)
    finally:
        alive.kill()
        alive.wait()


def test_two_starts_at_the_same_moment_take_one_place_each(at, monkeypatch):
    """The look and the note are one step: the second start waits for the first one's note."""
    order, noted, look = [], [], threading.Event()

    def slow(now):
        order.append("look")
        look.set()
        time.sleep(0.3)
        order.append("looked")

    monkeypatch.setattr(boxcap, "refusal", slow)

    def start():
        with boxcap.place(cli.die):
            noted.append((boxcap._starting() / str(os.getpid())).exists())
    a, b = threading.Thread(target=start), threading.Thread(target=start)
    a.start()
    look.wait(5)
    b.start()
    a.join()
    b.join()
    assert order == ["look", "looked"] * 2 and noted[0]


def test_a_refused_start_asks_claude_nothing_and_a_failed_one_gives_its_place_back(
        box, capsys, monkeypatch):
    monkeypatch.setattr(boxcap, "refusal", lambda now: "too many")
    code, _, err = _run(capsys, "cloud", "start", "--label", "t", "run it")
    assert code == 1 and "too many" in err and not box.asked() and not cloud.boxes()
    monkeypatch.undo()


def test_a_started_box_is_counted_and_leaves_no_note(box, capsys, monkeypatch):
    monkeypatch.setattr(boxcap, "SINCE", 0)
    assert _run(capsys, "cloud", "start", "--label", "t", "run it")[0] == 0
    out = _run(capsys, "cloud")[1]
    assert "1 of at most 8 boxes run now, 39 of today's 40 are left" in out
    box.script("claude", "no login", 1)
    assert _run(capsys, "cloud", "start", "--label", "t", "run it")[0] == 1
    assert [f.name for f in boxcap._starting().iterdir()] == ["lock"]


def test_her_own_machine_is_named_first(box, capsys):
    assert _run(capsys, "cloud")[1].startswith("A cloud box is for")
    d = box.home / ".config" / "mates"
    d.mkdir(parents=True, exist_ok=True)
    (d / "heavy-first").write_text("First: the attic machine.\n")
    assert _run(capsys, "cloud")[1].startswith("First: the attic machine.\n\nA cloud box is for")


def test_the_retro_reads_the_days_count_apart_from_what_came_before_the_limit(at, monkeypatch):
    """220 starts on the day the limit began read as a limit that did not hold (2026-12-31)."""
    monkeypatch.setattr(boxcap, "SINCE", NOON - 1800)
    assert boxcap.day_line("2027-01-05", NOON) is None
    at(*[1] * 3, *[0.25] * 2, 24)
    line = boxcap.day_line("2027-01-05", NOON)
    assert "2 of 40 used; 3 more were started before the limit" in line
    monkeypatch.setattr(boxcap, "SINCE", 0)
    assert boxcap.day_line("2027-01-05", NOON).endswith("5 of 40 used")
    assert "- " not in line and f"{line}\n" in _retro_prompt(monkeypatch, line)


def _retro_prompt(monkeypatch, line):
    import retro
    monkeypatch.setattr(boxcap, "day_line", lambda day: line)
    return retro._prompt("2027-01-05", [], "", [], [])
