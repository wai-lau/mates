"""Once a week the retro puts what it changed in the lessons on the open-items page under
Your checks, so the owner can strike any lesson (owner rule, 2026-12-01)."""
import json

import pytest

import lessonsweek
import retro
from test_retro_cmd import Retro

L1 = "Keep each brief in a file that survives a restart."
L2 = "Wait on Qwen with long blocking waits, not frequent polls."
L3 = "Name every file the task may edit in the brief."


def lessons(*ls):
    return "## Lessons\n\n### Briefs\n\n" + "".join(f"- {l}\n" for l in ls)


DOC = ("# Mates Open Items\n\nUpdated 2026-11-01 10:00\n\n## Open\n\n**1. A question?**\n\nWhy.\n\n"
       "## Your checks\n\nNone.\n\n## Offers\n\n**2.** An offer.\n\n## In progress\n\nstuff\n")


@pytest.fixture
def rt(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MATES_LEAD", raising=False)
    r = Retro(tmp_path, monkeypatch, capsys)
    r.doc = r.src / "OPEN-QUESTIONS.md"
    r.doc.write_text(DOC)
    return r


def _state(rt):
    return json.loads((retro._retros_dir() / "lessons-week.json").read_text())


def test_first_run_saves_a_baseline_and_writes_nothing(rt):
    rt.lessons.write_text(lessons(L1, L2))
    assert lessonsweek.weekly("2026-11-01") is None
    assert rt.doc.read_text() == DOC
    assert _state(rt) == {"day": "2026-11-01", "lessons": [L1, L2]}


def test_under_a_week_writes_nothing(rt):
    rt.lessons.write_text(lessons(L1, L2))
    lessonsweek.weekly("2026-11-01")
    rt.lessons.write_text(lessons(L1, L3))
    assert lessonsweek.weekly("2026-11-07") is None
    assert rt.doc.read_text() == DOC
    assert _state(rt)["day"] == "2026-11-01"


def test_a_week_on_lists_added_and_removed_as_status_not_a_check(rt):
    """Owner rule, 2026-12-10: the lead reviews the lessons itself; the list is status, not a
    check."""
    rt.lessons.write_text(lessons(L1, L2))
    lessonsweek.weekly("2026-11-01")
    rt.lessons.write_text(lessons(L1, L3))
    item = lessonsweek.weekly("2026-11-08")
    text = rt.doc.read_text()
    status = text.split("## Status that bears on the questions", 1)[1]
    checks = text.split("## Your checks", 1)[1].split("##", 1)[0]
    assert item and item.strip() in status and "Lessons the retro changed" not in checks
    assert "**Lessons the retro changed, 2026-11-01 to 2026-11-08.**" in status  # not numbered
    added, removed = status.split("Added:", 1)[1].split("Retired or merged:", 1)
    assert L3 in added and L2 not in added and L1 not in added
    assert L2 in removed and L1 not in removed and L3 not in removed
    assert "The lead reviews these" in status
    assert "**1. A question?**" in text and "**2.** An offer." in text and "stuff" in text
    assert not text.startswith(DOC.split("Updated", 1)[0] + "Updated 2026-11-01 10:00")  # stamp moved
    assert _state(rt) == {"day": "2026-11-08", "lessons": [L1, L3]}


def test_a_week_with_no_change_writes_nothing_but_moves_on(rt):
    rt.lessons.write_text(lessons(L1))
    lessonsweek.weekly("2026-11-01")
    assert lessonsweek.weekly("2026-11-09") is None
    assert rt.doc.read_text() == DOC
    assert _state(rt)["day"] == "2026-11-09"


def test_no_doc_yet_makes_one(rt):
    rt.doc.unlink()
    rt.lessons.write_text(lessons(L1))
    lessonsweek.weekly("2026-11-01")
    rt.lessons.write_text(lessons(L1, L2))
    lessonsweek.weekly("2026-11-08")
    text = rt.doc.read_text()
    assert "## Status that bears on the questions" in text and L2 in text
    assert "**Lessons the retro changed" in text


def test_the_daily_retro_runs_the_weekly_review(rt):
    rt.lessons.write_text(lessons(L1))
    rt.git("commit", "-qam", "lessons")
    rt.line("2026-11-01")
    assert rt.run("--date", "2026-11-01")[0] == 0
    assert _state(rt)["day"] == "2026-11-01"
