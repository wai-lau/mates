"""The weekly lessons review: once a week the retro lists what it changed in the lessons under
Your checks on the open-items page, so the owner can strike any lesson (owner rule, 2026-12-01).

The retro still changes lessons unattended; this only shows the week's changes. The state file
(`<retros>/lessons-week.json`) keeps the day of the last review and the lessons as they were."""

import datetime
import json
import re
import time

import lessons
import retro

WEEK_DAYS = 7
DOC_SKELETON = ("# Mates Open Items\n\nUpdated -\n\n## Open\n\nNone.\n\n## Offers\n\nNone.\n\n"
                "## Your checks\n\nNone.\n")


def _state_path():
    return retro._retros_dir() / "lessons-week.json"


def _save(day, current):
    retro._write(_state_path(), json.dumps({"day": day, "lessons": current}) + "\n")


def _item(n, since, day, added, gone):
    out = f"**{n}. Lessons the retro changed, {since} to {day}.**\n\n"
    out += "Added:\n\n" + ("".join(f"- {l}\n" for l in added) if added else "- none\n") + "\n"
    out += "Retired or merged:\n\n" + ("".join(f"- {l}\n" for l in gone) if gone else "- none\n") + "\n"
    out += "Say which added lesson to strike, and the lead removes it from `mates/lead-lessons.md`.\n\n"
    return out


def weekly(day):
    """Review the lessons if a week has passed since the last review; returns the item written to
    the open-items doc, or None (first run, under a week, or nothing changed)."""
    path = retro.SRC / retro.LESSONS_REL
    current = lessons.current_lessons(path.read_text() if path.exists() else "")
    sp = _state_path()
    if not sp.exists():
        _save(day, current)
        return None
    state = json.loads(sp.read_text())
    since = state["day"]
    if (datetime.date.fromisoformat(day) - datetime.date.fromisoformat(since)).days < WEEK_DAYS:
        return None
    before = state.get("lessons") or []
    added = [l for l in current if l not in before]
    gone = [l for l in before if l not in current]
    _save(day, current)
    if not added and not gone:
        return None
    doc = retro.SRC / retro.QUESTIONS_REL
    text = doc.read_text() if doc.exists() else DOC_SKELETON
    n = max([int(x) for x in re.findall(r"^\*\*(\d+)\.", text, re.M)] or [0]) + 1
    item = _item(n, since, day, added, gone)
    text = retro._add_to(text, "Your checks", item, before="In progress")
    text = retro.renumber(text)
    text = re.sub(r"^Updated .*$", time.strftime("Updated %Y-%m-%d %H:%M"), text, count=1, flags=re.M)
    retro._write(doc, text)
    return item
