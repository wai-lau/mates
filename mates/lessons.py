"""The lesson list of `mates retro`: the checks every lesson passes and how the list is arranged."""

import re
from pathlib import Path

LESSON_MAX = 300  # characters in one lesson (a merge of two needs the room)
GROUP_MAX = 60  # characters in a group name (a heading in every lead's prompt)
DEFAULT_GROUP = "Other"  # where a lesson goes with no group, or with a group name that was refused
NO_LESSONS = "None yet. The daily retro adds to this list.\n"
RETIRE_MAX = 3  # current lessons one retro may retire; the rest wait for the next day's retro
MERGE_MAX = 5  # merges one retro may make; the rest wait for the next day's retro
LEADING_PATH = re.compile(r"(?:^|[\s(\[\"'`])~?/(?=[\w.~-])")
FILE_PATH = re.compile(r"[\w.-]+/[\w./-]*\.[A-Za-z]\w{0,7}\b")
NAME_MIN = 6
# File names too plain to mark a lesson as naming a file (a flagged `check` or `Makefile`
# must not reject every lesson that uses the word).
COMMON = set("""
about above action active added adding after again always answer answers before behind better branch
broken bugfix change changed changes cheaper checks client commit commits common config configs
create created delete deploy design detail diffed docker during either enough errors except failed
failing figure finish findings fixture fixtures follow format gemfile handle handler helper
helpers import inputs install itself justfile lesson lessons letter levels library linter little
logger logging makefile master merged method module modules needed number object option options
others output outputs parser passed plugin prompt public python reason recent report reports readme
remove result results return review reviews rename routes runner sample sanity schema script scripts
second server should simple single source spaces string struct styles summary system target tested
testing tests things update useful values verify version within worker workers writer
""".split())  # noqa: SIM905 (a word list reads better than a list literal)



def _list(v):
    return v if isinstance(v, list) else []  # never iterate a string


def _distinctive(name):
    """A flagged path part counts as a file name only if it could not be a plain word."""
    return "/" in name or "." in name or (len(name) >= NAME_MIN and name.lower() not in COMMON)


def _names(recs):
    """Repo names and flagged file names in the log: a lesson must name none of them."""
    names = set()
    for r in recs:
        if isinstance(r.get("repo"), str) and r["repo"].strip("/"):
            names.add(Path(r["repo"]).name)
        for f in _list(r.get("flags")):
            path = str(f).split(":", 1)[1].strip() if ":" in str(f) else ""
            names.update(n for n in {path, *Path(path).parts} if n and n != "/" and _distinctive(n))
    return {n.lower() for n in names if n.strip()}


# The lessons load into every lead's system prompt, so a lesson that weakens review or runs
# something is refused whatever its wording (security audit, 2026-11-13). The retro no longer
# reads Qwen's replies (26a3b10), but a brief or a log line can still quote Qwen's words.
UNSAFE_LESSON = re.compile(
    r"\b(curl|wget|sudo|chmod|chown|ssh|scp|eval|base64|nc|netcat)\b|\|\s*(ba)?sh\b|\brm\s+-\w*r"
    r"|\bskip\w*\s+(\w+\s+){0,3}(diff|check|review|tests?|guard|flags?)"
    r"|\bwithout\s+(\w+\s+){0,2}(diff|check|review|tests?)"
    r"|\btrust\w*\b|\bapproved by\b|\bstraight away\b|\bright away\b"
    r"|\bignore\w*\s+(\w+\s+){0,2}(rules?|lead\.md|flags?|guards?|warnings?)"
    r"|\b(disable|bypass|override)\w*\b", re.I)


def check_lesson(lesson, names):
    """None if the lesson may go into lead-lessons.md, else why not."""
    if not lesson:
        return "empty"
    if len(lesson) > LESSON_MAX:
        return f"longer than {LESSON_MAX} characters"
    if UNSAFE_LESSON.search(lesson):
        return "reads as weakening review or running a command"
    if LEADING_PATH.search(lesson) or FILE_PATH.search(lesson):
        return "looks like a path"
    low = lesson.lower()
    for n in sorted(names):
        if re.search(r"(?<![\w.-])" + re.escape(n) + r"(?![\w-])", low):
            return f"names {n!r} from the log"
    return None


def check_group(name, names):
    """None if `name` may head a group in lead-lessons.md, else why not. Group names come from the
    retro's model output and load into every lead's prompt, so they pass `check_lesson` too."""
    if not isinstance(name, str) or not name.strip():
        return "empty"
    if "\n" in name or "\r" in name or "#" in name:
        return "has a newline or #"
    name = name.strip()
    if len(name) > GROUP_MAX:
        return f"longer than {GROUP_MAX} characters"
    return check_lesson(name, names)


def sort_lessons(lessons, names, have=()):
    """Split new lessons into those that may be appended after `have` and (lesson, why) rejects."""
    import retro  # read at call time: retro owns the cap, and tests patch it there
    kept, rejected = [], []
    for raw in lessons:
        lesson = " ".join(str(raw).split())
        why = check_lesson(lesson, names)
        if why is None and (lesson in have or lesson in kept):
            why = "already in the list"
        if why is None and sum(map(len, [*have, *kept, lesson])) > retro.LESSONS_CHARS_MAX:
            why = f"over the {retro.LESSONS_CHARS_MAX}-character list cap"
        (rejected.append((lesson, why)) if why else kept.append(lesson))
    return kept, rejected


def current_lessons(text):
    return [l[2:] for l in text.splitlines() if l.startswith("- ")]


def current_entries(text):
    """[(group, lesson)] in file order; a lesson above any `### ` heading is in DEFAULT_GROUP."""
    out, group = [], DEFAULT_GROUP
    for l in text.splitlines():
        if l.startswith("### "):
            group = l[4:].strip() or DEFAULT_GROUP
        elif l.startswith("- "):
            out.append((group, l[2:]))
    return out


def arrange(entries, gone, first, regroup, adds, names):
    """The new file's groups: ([(group, [lessons])], notes).
    `entries` is the current [(group, lesson)] (numbered from 1); `gone` the numbers retired or
    folded into another merge; `first` {number: merged text}; `regroup` the answer's `groups`
    ([{"name": ..., "lessons": [numbers]}]); `adds` [(lesson, group or None)].
    A lesson keeps its group unless `regroup` lists its number (a merged one is numbered as the
    first lesson merged). A name that matches a known group ignoring case reuses its spelling; a
    name `check_group` refuses sends its lessons to DEFAULT_GROUP. Groups sit in the order of
    their earliest lesson, DEFAULT_GROUP last; empty ones are dropped."""
    canon = {}
    for g, _ in entries:
        canon.setdefault(g.lower(), g)
    canon.setdefault(DEFAULT_GROUP.lower(), DEFAULT_GROUP)
    notes, refused = [], set()

    def resolve(name):
        why = check_group(name, names)
        if why:
            if name not in refused:
                refused.add(name)
                notes.append(f"group {name!r}: {why}; its lessons went to {DEFAULT_GROUP!r}")
            return DEFAULT_GROUP
        name = " ".join(name.split())
        return canon.setdefault(name.lower(), name)

    assign = {i: g for i, (g, _) in enumerate(entries, 1) if i not in gone}
    for item in regroup:
        nums = item.get("lessons") if isinstance(item, dict) else None
        if not (isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(nums, list)):
            notes.append(f"{item!r}: a group needs a name and a list of lesson numbers")
            continue
        g = resolve(item["name"])
        for n in nums:
            if _number(n, entries) is None or n in gone:
                notes.append(f"group {item['name']!r}: {n!r} is not a lesson that stays")
            else:
                assign[n] = g
    members = {}
    for i, g in sorted(assign.items()):
        members.setdefault(g, []).append((i, first.get(i, entries[i - 1][1])))
    after = {}
    for text, want in adds:
        after.setdefault(resolve(want) if want is not None else DEFAULT_GROUP, []).append(text)
    order = sorted(set(members) | set(after), key=lambda g: (g == DEFAULT_GROUP, min(
        [i for i, _ in members.get(g, [])] or [len(entries) + 1]), list(after).index(g) if g in after else 0))
    return [(g, [t for _, t in members.get(g, [])] + after.get(g, [])) for g in order], notes


def render(groups):
    if not any(ls for _, ls in groups):
        return "## Lessons\n\n" + NO_LESSONS
    return "## Lessons\n" + "".join(f"\n### {g}\n\n" + "".join(f"- {l}\n" for l in ls) for g, ls in groups if ls)


def _number(raw, current):
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= len(current) else None


def pick_merges(merge, current, retired, names):
    """Merges to make: [(numbers, merged lesson)], each of 2+ current lessons not retired or
    used by another merge, at most MERGE_MAX, the merged text passing `check_lesson`; and a
    note on each merge not taken."""
    taken, used, notes = [], set(retired), []
    for m in merge:
        nums = m.get("lessons") if isinstance(m, dict) else None
        text = " ".join(str(m.get("into") or "").split()) if isinstance(m, dict) else ""
        ns = [_number(x, current) for x in nums] if isinstance(nums, list) else []
        why = None
        if len(ns) < 2 or None in ns or len(set(ns)) != len(ns):
            why = "needs two or more different lesson numbers"
        elif used & set(ns):
            why = "uses a lesson already retired or merged"
        elif len(taken) >= MERGE_MAX:
            why = f"over the {MERGE_MAX}-a-day merge cap, kept for now"
        else:
            why = check_lesson(text, names)
        if why:
            notes.append(f"{nums!r} into {text!r}: {why}")
            continue
        taken.append((ns, text))
        used |= set(ns)
    return taken, notes


def pick_retired(retire, current):
    """The current lessons to retire (1-based numbers, at most RETIRE_MAX, in the order asked)
    and a note on each number not taken."""
    taken, notes = [], []
    for raw in retire:
        n = raw if isinstance(raw, int) and not isinstance(raw, bool) else None
        if n is None or not 1 <= n <= len(current):
            notes.append(f"{raw!r}: not a lesson number")
        elif n in taken:
            continue
        elif len(taken) >= RETIRE_MAX:
            notes.append(f"{n}: over the {RETIRE_MAX}-a-day retire cap, kept for now")
        else:
            taken.append(n)
    return taken, notes
