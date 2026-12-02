"""`mates retro`: the daily retro of the mates audit log.

For each day it reads that day's log lines, cut to the lead's own words (question
text removed, each flag cut to its kind, `detail` dropped: those are the parts Qwen
wrote or chose), plus the messages sent to Qwen that day (the leads' briefs and
answers, and Wai's own messages, from OpenCode's sessions; never Qwen's replies, so
Qwen's words can't become lessons), plus the current lessons and the last 7 retros, and asks
a no-tools `claude -p` for findings, lessons to add, merge and retire, and proposals. It
writes `~/.claude/mates/retros/<day>.md`, applies the lessons to `mates/lead-lessons.md`
itself, with no one's approval (owner rule, 2026-11-16: the agent that runs the retro appends the lessons
itself, without waiting for approval): new lessons are
appended, overlapping ones merged (at most MERGE_MAX merges a day), at most RETIRE_MAX
wrong ones retired a day, the list stays under LESSONS_CHARS_MAX characters (owner rule, 2026-11-16: allow
as many lessons as Claude can handle), and every lesson
passes `check_lesson`. The file is committed only when the
mates checkout is on main and that file is its only change. Proposals go to the
checkout's gitignored OPEN-QUESTIONS.md. Nothing else is changed.

Chat lines are capped per day (CHAT_MAX, 300000 characters); when the cap is hit
the oldest lines go first, and a line says how many were dropped. Each chat
line is at most 2000 characters (long messages are cut).

With no --date it covers every log day before today (UTC, the log's clock) that has
no retro file, oldest first, so a late or missed run (or a manual --date run) loses
nothing. --date takes a finished day only: today or later is refused.
"""
import argparse
import datetime
import fcntl
import itertools
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import claudejson
import cli
import fsutil
import lessons
import logrec
import session

SRC = cli.HERE.parent  # the mates source checkout: the one ~/bin/mates resolves to
PROMPT = cli.HERE / "prompts" / "retro.md"
CLAUDE_ARGS = ["-p", "--tools", "", "--strict-mcp-config", "--setting-sources", "project",
               "--output-format", "json"]
CLAUDE_TIMEOUT_S = 600
LAST_RETROS = 7
# The whole list, in characters: about 10K tokens of every lead's system prompt (cached), a
# guard against runaway growth rather than a target. Merges keep the list free of repeats.
LESSONS_CHARS_MAX = 40000
LESSONS_REL = "mates/lead-lessons.md"
LOG_HEADER = "## Log lines"
CHAT_MAX = 300000  # characters of chat lines per day; past this, the oldest lines go first
CHAT_PER_LINE = 2000  # each chat line is at most this many characters
# What the retro may see of a log line: the lead's (or Wai's) words and the numbers.
# `detail` is left out: it holds check output tails, which Qwen's code wrote.
SAFE_FIELDS = (set(logrec.FIELDS) | set(logrec.PILOT_FIELDS)) - {"detail"}

# The lesson logic lives in lessons.py; every name stays reachable here.
LESSON_MAX = lessons.LESSON_MAX
GROUP_MAX = lessons.GROUP_MAX
DEFAULT_GROUP = lessons.DEFAULT_GROUP
NO_LESSONS = lessons.NO_LESSONS
RETIRE_MAX = lessons.RETIRE_MAX
MERGE_MAX = lessons.MERGE_MAX
LEADING_PATH = lessons.LEADING_PATH
FILE_PATH = lessons.FILE_PATH
NAME_MIN = lessons.NAME_MIN
COMMON = lessons.COMMON
_list = lessons._list
_distinctive = lessons._distinctive
_names = lessons._names
UNSAFE_LESSON = lessons.UNSAFE_LESSON
check_lesson = lessons.check_lesson
check_group = lessons.check_group
sort_lessons = lessons.sort_lessons
current_lessons = lessons.current_lessons
current_entries = lessons.current_entries
arrange = lessons.arrange
render = lessons.render
_number = lessons._number
pick_merges = lessons.pick_merges
pick_retired = lessons.pick_retired


class RetroError(Exception):
    pass


def _today():
    return datetime.datetime.now(datetime.UTC).date()


def _retros_dir():
    return cli.LOG.parent / "retros"


def _records():
    if not cli.LOG.exists():
        return []
    recs = []
    for line in cli.LOG.read_text().splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            recs.append(r)
    return recs


def _day(rec):
    ts = rec.get("ts")
    return ts[:10] if isinstance(ts, str) else None


def clean(rec):
    """The log line as the retro sees it."""
    out = {k: v for k, v in rec.items() if k in SAFE_FIELDS}
    if "questions" in out:  # the count stays; only the answers (the lead's or Wai's) are kept
        out["questions"] = [{"a": q.get("a")} if isinstance(q, dict) else {} for q in _list(out["questions"])]
    if "flags" in out:  # `kind:path` -> `kind`: the path is Qwen's choice
        out["flags"] = [str(f).split(":", 1)[0] for f in _list(out["flags"])]
    return out



def _sent_lines(root, day):
    """The lead's private send record for `day`: each successful send/answer the lead
    performed that day. Lines that do not parse or lack the required fields are skipped."""
    path = cli.sent_path(root, day)
    if not path.exists():
        return []
    lines = []
    try:
        with path.open() as f:
            for line in f:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                    if not isinstance(obj, dict):
                        continue
                    ts = obj.get("ts")
                    text = obj.get("text")
                    if not isinstance(ts, str) or not isinstance(text, str):
                        continue
                    hhmmss = ts[11:19] if len(ts) >= 19 else ""
                    lines.append({"from": "lead", "time": hhmmss, "text": text})
                except (json.JSONDecodeError, KeyError, TypeError):
                    continue
    except OSError:
        return lines
    return lines



def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def _chat_prompt(day, chats):
    """The chat section of the retro prompt. CHAT_MAX caps the day's chat lines across all
    repos together; past it, the oldest lines go first."""
    rows = []  # (time, repo, json line), every repo
    for repo, lines in chats.items():
        for line in lines:
            l = dict(line)
            if l.get("from") != "lead" and len(l.get("text") or "") > CHAT_PER_LINE:  # briefs stay whole; others cut
                l["text"] = l["text"][:CHAT_PER_LINE] + " [cut]"
            rows.append((l.get("time") or "", repo, json.dumps(l, sort_keys=True)))
    total = sum(len(r[2]) + 1 for r in rows)
    drop = set()
    for i in sorted(range(len(rows)), key=lambda i: rows[i][0]):
        if total <= CHAT_MAX:
            break
        drop.add(i)
        total -= len(rows[i][2]) + 1
    parts = []
    if drop:
        parts.append(f"[{len(drop)} earlier chat line(s) dropped to stay under {CHAT_MAX} characters]")
    for repo in chats:
        kept = [r[2] for i, r in enumerate(rows) if r[1] == repo and i not in drop]
        parts.append(f"## Messages sent to Qwen on {day} in {Path(repo).name} (one JSON line per message)")
        parts.append("Each line is a brief or answer a lead sent to Qwen, from mates' own record: "
                     "\"from\": \"lead\".")
        parts.append("\n".join(kept))
    return "\n\n".join(parts)


ANSWERED_REL = "docs/archaeology.md"
QUESTIONS_REL = "OPEN-QUESTIONS.md"
NONE_LINE = re.compile(r"^[ \t]*none\.?[ \t]*$", re.I | re.M)


def _section(text, name):
    """(start, end) of the body of the `## name` section in `text`, or None."""
    m = re.search(r"^## " + re.escape(name) + r"[ \t]*\n", text, re.M)
    if not m:
        return None
    nxt = re.search(r"^## ", text[m.end():], re.M)
    return m.end(), m.end() + nxt.start() if nxt else len(text)


def _context():
    """What the retro must know before it proposes anything, each as data: the lead's rules, the
    owner's answered decisions (the table) and the open questions (the file is gitignored)."""
    parts = ["## The lead's rules (`lead.md`, data)\n", (cli.HERE / "lead.md").read_text().strip() + "\n"]
    try:
        rows = [l for l in (SRC / ANSWERED_REL).read_text().splitlines() if l.startswith("|")]
    except OSError:
        rows = []
    parts += ["## Wai's answered decisions, newest first (data; propose nothing already answered)\n",
              "\n".join(rows) + "\n" if rows else "None yet.\n"]
    try:
        text = (SRC / QUESTIONS_REL).read_text()
        span = _section(text, "Open")
        open_q = text[span[0]:span[1]].strip() if span else ""
    except OSError:
        open_q = ""
    parts += ["## Open questions (data; propose nothing already open)\n", open_q + "\n" if open_q else "None.\n"]
    return parts


GAP_HOURS = 4


def _stamp(ts):
    try:
        return datetime.datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return None


def _lead_times(repo):
    """Epoch times of every message in the repo's lead transcripts (~/.claude/projects/<key>/)."""
    times = []
    for f in (session.PROJECTS_DIR / session.repo_key(repo)).glob("*.jsonl"):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"timestamp"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    t = _stamp(d.get("timestamp")) if isinstance(d, dict) else None
                    if t is not None:
                        times.append(t)
        except OSError:
            continue
    return times


def gap_lines(lines):
    """One line per stretch over GAP_HOURS between two log rows of a repo (same day) in which the
    repo's lead conversation still has messages: the lead worked and logged nothing."""
    by_repo = {}
    for r in lines:
        t = _stamp(r.get("ts"))
        if t is not None and r.get("repo"):
            by_repo.setdefault(r["repo"], []).append(t)
    out = []
    for repo, ts in sorted(by_repo.items()):
        ts.sort()
        active = None
        for a, b in itertools.pairwise(ts):
            if b - a <= GAP_HOURS * 3600:
                continue
            if active is None:
                active = _lead_times(repo)
            if any(a < t < b for t in active):
                hm = lambda x: time.strftime("%H:%M", time.gmtime(x))  # noqa: E731
                out.append(f"{Path(repo).name}: no log rows {hm(a)}-{hm(b)} ({(b - a) / 3600:.1f} h) "
                           "while the lead was active")
    return out


def _prompt(day, lines, lessons_text, prior, chats):
    numbered, last = "", None
    for n, (g, l) in enumerate(current_entries(lessons_text), 1):
        if g != last:
            numbered += f"### {g}\n"
            last = g
        numbered += f"{n}. {l}\n"
    parts = [PROMPT.read_text(), *_context(),
             "## Current lessons (by group, numbered for `retire`, `merge` and `groups`)\n",
             numbered or "None yet.\n"]
    parts.append(f"## The last {LAST_RETROS} retros\n")
    parts += [p.read_text().strip() + "\n" for p in prior] or ["None yet.\n"]
    parts.append(f"{LOG_HEADER} for {day} (one JSON object per line)\n")
    parts.append("".join(json.dumps(clean(r), sort_keys=True) + "\n" for r in lines))
    gaps = gap_lines(lines)
    if gaps:
        parts.append("## Stretches with no log row (computed, data)\n\n" + "".join(g + "\n" for g in gaps))
    if chats:
        parts.append(_chat_prompt(day, chats))
    return "\n".join(parts)


def ask_claude(prompt):
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # the subscription, not the API
    try:
        with fsutil.private_cwd() as cwd:  # fresh and private: nothing planted there can run as Wai
            r = subprocess.run([cli._claude(), *CLAUDE_ARGS], input=prompt, capture_output=True, text=True,
                               timeout=CLAUDE_TIMEOUT_S, cwd=cwd, env=env)
    except (OSError, subprocess.TimeoutExpired, fsutil.UnsafeDir) as e:
        raise RetroError(f"claude did not run: {e}") from e
    if r.returncode != 0:
        raise RetroError(f"claude exited {r.returncode}: {r.stderr.strip()[-300:]}")
    text = claudejson.parse(r.stdout)["result"].strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        d = json.loads(text)
    except ValueError as e:
        raise RetroError("claude's answer is not JSON") from e
    if not (isinstance(d, dict) and isinstance(d.get("findings_md"), str)
            and all(isinstance(d.get(k, []), list) for k in ("add", "merge", "retire", "proposals", "groups", "fixes"))):
        raise RetroError("claude's answer lacks findings_md, or add, merge, retire, groups, proposals or fixes is not a list")
    proposals = [" ".join(str(p).split()) for p in d.get("proposals") or [] if str(p).strip()]
    fixes = [" ".join(str(p).split()) for p in d.get("fixes") or [] if str(p).strip()]
    return (d["findings_md"], d.get("add") or [], d.get("merge") or [], d.get("retire") or [], d.get("groups") or [],
            proposals, fixes)


def _git(*a):
    return subprocess.run(["git", "-C", str(SRC), *a], capture_output=True, text=True)


def commit_lessons(day, changed):
    """Commit lead-lessons.md if allowed; returns what happened, for the retro file."""
    if not changed:
        return "lessons unchanged: nothing to commit"
    branch = _git("symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    if branch != "main":
        return f"not committed: the mates checkout is on {branch or 'a detached HEAD'}, not main"
    st = _git("status", "--porcelain")
    if st.returncode != 0:
        return f"not committed: git status failed: {st.stderr.strip()}"
    others = [l[3:] for l in st.stdout.splitlines() if l[3:] != LESSONS_REL]
    if others:
        return "not committed: the mates checkout has other changes: " + ", ".join(others)
    r = _git("commit", "-q", "-m", f"mates: lessons from retro {day}", "--", LESSONS_REL)
    if r.returncode != 0:
        return f"not committed: git commit failed: {(r.stderr or r.stdout).strip()[-300:]}"
    return "committed " + _git("rev-parse", "--short", "HEAD").stdout.strip()


def append_proposals(day, proposals, fixes=()):
    """Proposals become numbered questions under `## Open`, fixes numbered offers under `## Offers` (one running count)."""
    if not proposals and not fixes:
        return
    path = SRC / QUESTIONS_REL
    text = path.read_text() if path.exists() else \
        "# Open questions\n\nUpdated -\n\n## Open\n\n## Offers\n\n## Status that bears on the questions\n"
    n = max([int(x) for x in re.findall(r"^\*\*(\d+)\.", text, re.M)] or [0])
    entries = ""
    for p in proposals:
        n += 1
        entries += (f"**{n}. Should mates take this retro proposal: {p.rstrip('.?')}?**\n\n"
                    f"Proposed by the daily retro for {day}; nothing was applied.\n\n")
    text = _add_to(text, "Open", entries, before="Offers")
    found = f"(found by the daily retro for {day}; nothing was applied)"
    offers = "".join(f"**{n + i}.** {f.rstrip('.')} {found}\n\n" for i, f in enumerate(fixes, 1))
    text = _add_to(text, "Offers", offers, before="Status that bears on the questions")
    stamp = time.strftime("Updated %Y-%m-%d %H:%M")
    text = re.sub(r"^Updated .*$", stamp, text, count=1, flags=re.M)
    _write(path, text)


def _add_to(text, name, entries, before):
    """Put `entries` at the end of the `## name` section (made, ahead of `## before` or at the end,
    if missing), dropping the section's placeholder `None.` line."""
    if not entries:
        return text
    span = _section(text, name)
    if not span:
        nxt = re.search(r"^## " + re.escape(before) + r"[ \t]*$", text, re.M)
        at = nxt.start() if nxt else len(text)
        return text[:at].rstrip("\n") + f"\n\n## {name}\n\n" + entries + (("\n" + text[at:]) if nxt else "")
    body = NONE_LINE.sub("", text[span[0]:span[1]]).strip("\n")
    body = ((body + "\n\n") if body else "") + entries
    return text[:span[0]] + "\n" + body.rstrip("\n") + "\n" + ("\n" + text[span[1]:] if text[span[1]:] else "")


def _group_list(entries):
    out = []
    for g, l in entries:
        if out and out[-1][0] == g:
            out[-1][1].append(l)
        else:
            out.append((g, [l]))
    return out


def run_day(day, lines, names, chats):
    lessons_path = SRC / LESSONS_REL
    old = lessons_path.read_text() if lessons_path.exists() else ""
    prior = sorted(p for p in _retros_dir().glob("*.md") if p.stem < day)[-LAST_RETROS:]
    findings, add, merge, retire, regroup, proposals, fixes = ask_claude(_prompt(day, lines, old, prior, chats))
    entries = current_entries(old)
    current = [l for _, l in entries]
    taken, notes = pick_retired(retire, current)
    merges, merge_notes = pick_merges(merge, current, taken, names)
    notes += merge_notes
    first = {ns[0]: text for ns, text in merges}
    gone = set(taken) | {n for ns, _ in merges for n in ns[1:]}
    have = [first.get(i, l) for i, l in enumerate(current, 1) if i not in gone]
    where = {}  # new lesson text -> the group asked for, if any
    for a in add:
        if isinstance(a, dict):
            where.setdefault(" ".join(str(a.get("lesson") or "").split()), a.get("group"))
    added, rejected = sort_lessons([a.get("lesson") or "" if isinstance(a, dict) else a for a in add], names, have)
    groups, group_notes = arrange(entries, gone, first, regroup,
                                  [(l, where.get(l) if isinstance(where.get(l), str) else None) for l in added], names)
    notes += group_notes
    kept = [l for _, ls in groups for l in ls]
    new = old if groups == _group_list(entries) else render(groups)
    if new != old:
        _write(lessons_path, new)
    committed = commit_lessons(day, new != old)
    append_proposals(day, proposals, fixes)
    __import__("lessonsweek").weekly(day)  # a late import: lessonsweek imports retro
    out = [f"# Retro {day}\n", findings.strip() + "\n",
           f"## Lessons\n\nAdded {len(added)}, merged {len(merges)}, retired {len(taken)}; {len(kept)} in "
           f"{LESSONS_REL}; {committed}.\n"]
    if added:
        home = {l: g for g, ls in groups for l in ls}
        out.append("Added:\n\n" + "".join(f"- {l} (in {home[l]})\n" for l in added))
    if merges:
        out.append("Merged:\n\n" + "".join(f"- {' + '.join(current[n - 1] for n in ns)} -> {text}\n"
                                            for ns, text in merges))
    if taken:
        out.append("Retired:\n\n" + "".join(f"- {current[n - 1]}\n" for n in taken))
    if notes:
        out.append("Not applied:\n\n" + "".join(f"- {x}\n" for x in notes))
    if rejected:
        out.append("Rejected:\n\n" + "".join(f"- {l} ({why})\n" for l, why in rejected))
    out.append("## Proposals (in OPEN-QUESTIONS.md, not applied)\n\n"
               + ("".join(f"- {p}\n" for p in proposals) if proposals else "None.\n"))
    if fixes:
        out.append("## Fixes (under Offers in OPEN-QUESTIONS.md, not applied)\n\n" + "".join(f"- {f}\n" for f in fixes))
    _write(_retros_dir() / f"{day}.md", "\n".join(out))
    print(f"retro {day}: {len(lines)} log lines, {len(added)} lessons added, {len(merges)} merged, "
          f"{len(taken)} retired, "
          f"{len(rejected)} rejected, {len(proposals)} proposals; {committed}")


def _days(recs, date):
    if date:
        return [date]
    have = sorted({_day(r) for r in recs if _day(r)})
    done = {p.stem for p in _retros_dir().glob("*.md")}
    today = _today().isoformat()
    return [d for d in have if d < today and d not in done]


def main(args):
    p = argparse.ArgumentParser(prog="mates retro", usage="mates retro [--date YYYY-MM-DD]")
    p.add_argument("--date", type=lambda s: datetime.date.fromisoformat(s).isoformat())
    a = p.parse_args(args)
    if a.date and a.date >= _today().isoformat():
        cli.die(f"retro {a.date}: that day is not over yet (today is {_today().isoformat()}, UTC)", 1)
    cli.LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(cli.LOG.parent / "retro.lock", "w") as lk:  # one retro at a time
        fcntl.flock(lk, fcntl.LOCK_EX)
        recs = _records()
        names = _names(recs)
        days = _days(recs, a.date)
        if not days:
            print("retro: nothing to do (every finished log day has a retro)")
        # Chat data is read once: all repos, all days the retro covers
        chats_for = {}
        for day in days:
            for repo in {r.get("repo") for r in recs if r.get("repo")}:
                chats_for[(day, repo)] = _sent_lines(repo, day)
        for day in days:
            lines = [r for r in recs if _day(r) == day]
            chats = {}
            for (d, repo), cl in chats_for.items():
                if d == day and cl:
                    chats[repo] = cl
            if not lines and not chats:
                print(f"retro {day}: no log lines, skipped")
                continue
            try:
                run_day(day, lines, names, chats)
            except RetroError as e:
                cli.die(f"retro {day}: {e}", 1)
    return 0
