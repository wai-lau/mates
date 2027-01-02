"""How a cloud box ended (boxends.py), its label, and the log row that names it."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import time

import pytest

import cli
import cloud
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_cloud import _git, box  # noqa: F401  (fixture)

boxends = cloud.boxends

A, B = "session_01AAAAAAAAaaaaaa", "session_01BBBBBBBBbbbbbb"
LOOK = "mcp__claude-code-remote__list_events"


@pytest.fixture
def two(box, monkeypatch):
    """Two boxes that the game's chat started, their briefs alike but for the seed."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", box.sid("game"))
    brief = "Run the balance simulation of this game on all of the four cores of the box, then "
    rows = [{"at": time.time() - 60, "id": i, "name": "Sims", "root": str(box.root),
             "branch": "main", "what": brief[:60], "brief": f"{brief}{end}", "key": key,
             "chat": box.sid("game")}
            for i, key, end in ((A, "aa11", "report seed 1"), (B, "bb22", "report seed 2"))]
    box.keep = lambda: (cloud._file().parent.mkdir(parents=True, exist_ok=True), cloud._file()
                        .write_text("".join(json.dumps(r) + "\n" for r in rows)))
    box.rows = rows
    box.keep()
    return box


def _look(w, sid, text, **more):
    """The chat reads box `sid` with list_events, and sees `text`."""
    p = next(cli.session.PROJECTS_DIR.glob(f"*/{w.sid('game')}.jsonl"))
    use = {"type": "tool_use", "id": f"toolu_{time.time_ns()}", "name": LOOK,
           "input": {"session_id": sid, **more}}
    got = {"type": "tool_result", "tool_use_id": use["id"],
           "content": [{"type": "text", "text": text}]}
    with open(p, "a") as f:
        for part in (use, got):
            f.write(json.dumps({"message": {"content": [part]}}) + "\n")


def _state(sid=A):
    return boxends.ends(cloud.boxes())[sid][0]


BUSY = "[Claude calls Bash 2026-12-29 14:54 UTC]\n  python run.py"
OVER = "[Claude 2026-12-29 15:00 UTC]\n  all of it ran{}\n\n[turn ended 2026-12-29 15:01 UTC]\n"


@pytest.mark.parametrize("seen, state", [
    ([], "unknown"),
    ([BUSY], "at work"),
    ([OVER.format("")], "ended"),
    ([OVER.format("\n  `Mates-Box: aa11 done`")], "done"),
    ([OVER.format("\n  Mates-Box: aa11 failed")], "failed"),
    ([OVER.format("\n  Mates-Box: aa11 red")], "red"),
    ([OVER.format("\n  Mates-Box: aa11 stopped")], "stopped"),
    ([OVER.format("\n  Mates-Box: aa11 red"), BUSY], "red"),
    ([OVER.format("\n  Mates-Box: bb22 failed")], "ended"),  # another box's line
    ([BUSY, OVER.format("")], "ended"),
    ([OVER.format("") + BUSY.replace("14:54", "15:30")], "at work"),  # a new turn since
    ([OVER.format("\n  Mates-Box: aa11 done"), BUSY], "done"),
    (["  [turn ended 2026-12-29 15:01 UTC]\n" + BUSY], "at work"),  # the box's own words
    (["Error: no such session"], "unknown"),
])
def test_the_end_is_read_from_what_the_chat_saw(two, seen, state):
    for text in seen:
        _look(two, A, text)
    assert _state(A) == state and _state(B) == "unknown"


@pytest.mark.parametrize("word, says", [("red", "some tests red"), ("stopped", "its time limit"),
                                        ("failed", "failed 12-")])
def test_red_tests_a_time_limit_and_a_run_that_failed_read_apart(two, capsys, word, says):
    _look(two, A, OVER.format(f"\n  Mates-Box: aa11 {word}"))
    assert says in _run(capsys, "cloud")[1]
    assert cloud.boxcap.count(time.time())[0] == [two.rows[1]["at"]]  # its place is free again


def test_an_older_page_of_a_box_says_nothing_of_its_end(two):
    _look(two, A, OVER.format(""), before_id="x")
    assert _state() == "unknown"


def test_the_last_commit_of_a_box_says_how_it_ended(two):
    _git(two.root, "commit", "-q", "--allow-empty", "-m", "results\n\nMates-Box: aa11 failed")
    _look(two, A, BUSY)
    assert _state(A) == "failed" and _state(B) == "unknown"


def test_a_repo_that_is_gone_ends_nothing(two):
    two.rows[0]["root"] = str(two.src / "gone")
    two.keep()
    assert _state() == "unknown"


def test_a_brief_asks_for_the_end_and_the_label_is_kept(box, capsys):
    code, _, err = _run(capsys, "cloud", "start", "--label", "seed 7, old", "run it")
    (r,) = cloud.boxes()
    assert code == 0 and r["label"] == "seed 7 old" and r["brief"] == "run it", err
    assert f"`Mates-Box: {r['key']} done`" in box.got()[-1]
    assert all(f"`{word}`" in box.got()[-1] for word in ("red", "stopped", "failed"))
    assert "seed 7 old: run it [no end seen]" in _run(capsys, "cloud")[1]


@pytest.mark.parametrize("label", [[], ["--label", " "]])
def test_a_box_without_a_label_is_not_started(box, capsys, label):
    """About 180 boxes of one evening had none, and no row could name them (2026-12-31)."""
    code, _, err = _run(capsys, "cloud", "start", *label, "run it")
    assert code == 2 and "--label" in err and cloud.boxes() == []
    assert not list(box.src.parent.rglob("claude.got"))  # claude was never asked


def test_briefs_that_start_alike_are_told_apart(two, capsys):
    out = _run(capsys, "cloud")[1]
    assert "... 1 [" in out and "... 2 [" in out and "Run the balance" not in out
    two.rows[1]["brief"] = "Build the site"
    two.keep()
    assert "Run the balance" in _run(capsys, "cloud")[1]


def _row(capsys, *more, summary="tuned"):
    code, _, err = _run(capsys, "log-route", "claude-self", summary, "r", "--why", "ops",
                        "--checked", "read", *more)
    rows = cloud.logrec.records(cli.LOG) or [{}]
    return code, rows[-1], err


@pytest.mark.parametrize("name", [A, "aaaaaa", "old rule"])
def test_a_row_names_its_boxes_and_the_list_shows_it(two, capsys, name):
    two.rows[0]["label"] = "old rule"
    two.keep()
    _look(two, A, OVER.format(""))
    code, row, err = _row(capsys, "--boxes", name)
    assert code == 0 and row["boxes"] == [A] and row["why"] == "ops" and "no end" not in err, err
    assert f"without saying how; used by {row['task_id']}]" in _run(capsys, "cloud")[1]
    day = time.strftime("%Y-%m-%d", time.gmtime(two.rows[0]["at"]))
    first, second = boxends.day_lines(day, cloud.logrec.records(cli.LOG))
    assert first.endswith(f"ended 12-29 15:01, without saying how; used by {row['task_id']})")
    assert "old rule: Run" in first and second.endswith("seed 2 (no end seen)")


def test_one_label_names_a_whole_batch(two, capsys):
    for r in two.rows:
        r["label"] = "m5"
    two.keep()
    assert sorted(_row(capsys, "--boxes", "m5")[1]["boxes"]) == [A, B]


def test_an_unknown_box_is_refused_and_nothing_logged(two, capsys):
    code, row, err = _row(capsys, "--boxes", "aaaaaa,nope")
    assert code == 2 and "no box 'nope'" in err and row == {}
    assert _row(capsys, "--boxes", "aaaa")[0] == 2  # too short to be sure


def test_a_row_on_a_box_with_no_end_is_told(two, capsys):
    code, row, err = _row(capsys, "--boxes", "aaaaaa,bbbbbb")
    assert code == 0 and "no end is on hand for aaaaaa, bbbbbb" in err and row["boxes"] == [A, B]


def test_a_row_that_speaks_of_boxes_is_asked_for_them(two, capsys):
    assert "--boxes" in _row(capsys, summary="tuned; boxes pending")[2]
    assert "--boxes" not in _row(capsys, summary="tuned again")[2]
    for r in two.rows:
        r["at"] -= 3 * 86400
    two.keep()
    assert "--boxes" not in _row(capsys, summary="the Server box")[2]


def test_a_record_that_names_no_chat_is_read_in_this_one(two, capsys):
    two.rows[0].pop("chat")
    two.keep()
    _look(two, A, OVER.format(""))
    assert _state() == "ended"
