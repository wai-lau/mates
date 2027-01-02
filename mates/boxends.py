"""How each cloud box ended, and which log row used it (the retro for 2026-12-30: 80 boxes in a day,
and nothing said which finished, failed or were used).

No box can write to this machine, so its end is read from what is here already: its last commit
(every brief asks for a line `Mates-Box: <key> done`, `red`, `stopped` or `failed` in it), or the
last look its chat took at it with Claude's list_events tool. A log row names its boxes with
`log-route --boxes`."""
import calendar
import json
import re
import sys
import time
from pathlib import Path

import chats
import cli
import cloud
from gitsafe import GitError, git_lead

READ = b"claude-code-remote__list_events"
SAYS = ("done", "red", "stopped", "failed")  # what a box can say of its own end
MARK = rf"Mates-Box: *{{}} +({'|'.join(SAYS)})\b"
STAMP = r"(\d{4}-\d\d-\d\d \d\d:\d\d) UTC\]"
ENDED = re.compile(r"^\[turn ended " + STAMP, re.M)
AT_WORK = re.compile(r"^\[(?!turn ended)[^\n]*? " + STAMP, re.M)
SPEAKS_OF_BOXES = re.compile(r"\b(cloud )?box(es)?\b", re.I)
SHORT_ID = 6  # the last characters of an id that name a box
PART = 4      # the fewest characters of a label that name its box
SHOWN = 8     # labels a refusal lists


def rule(key):
    """The brief's line that makes the box say how it ended."""
    return (f"The last line of the report is `Mates-Box: {key} done`; with `red` in place of "
            "`done` if all of it ran but some tests or checks failed, `stopped` if the time ran "
            "out before all of it ran, `failed` if it could not run. If you pushed results, also "
            "push one last commit with that line at the end of its message (git commit "
            "--allow-empty).")


def _utc(text):
    return calendar.timegm(time.strptime(text, "%Y-%m-%d %H:%M"))


def _commits(root):
    """[(time, message)] of the commits on hand in `root` that say how a box ended."""
    try:
        out = git_lead(root, "log", "--all", f"--since={cloud.KEEP_S // 86400 + 1}.days",
                       "--grep=^Mates-Box: ", "--format=%ct%x00%B%x01").stdout
    except (GitError, OSError):  # a worktree that is gone
        return []
    pairs = (c.strip().split("\0", 1) for c in out.split("\1") if "\0" in c)
    return [(int(at), text) for at, text in pairs]


def _text(content):
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", "") for c in content or [] if isinstance(c, dict))


def _looks(chat):
    """{box id: [what list_events showed]} in a chat's transcript, oldest first. A transcript can be
    hundreds of MB: only the lines of these calls are parsed."""
    path, asked, out = chats.transcript(chat), {}, {}
    if not path:
        return out
    with open(path, "rb") as f:
        for raw in f:
            if READ not in raw and not any(k in raw for k in asked):
                continue
            try:
                parts = json.loads(raw)["message"]["content"]
            except (ValueError, KeyError, TypeError):
                continue
            for p in parts if isinstance(parts, list) else []:
                if p.get("type") == "tool_use" and p.get("name", "").encode().endswith(READ):
                    if not p["input"].get("before_id"):  # an older page says nothing of the end
                        asked[p["id"].encode()] = p["input"].get("session_id")
                elif p.get("type") == "tool_result" and (
                        sid := asked.pop(str(p.get("tool_use_id")).encode(), None)):
                    out.setdefault(sid, []).append(_text(p.get("content")))
    return out


def _last(pattern, text):
    found = pattern.findall(text)
    return _utc(found[-1]) if found else None


def _end(r, commits, looks):
    """(outcome, when) of one box: a word of SAYS, ended (it did not say how), at work or
    unknown."""
    says = re.compile(MARK.format(re.escape(r["key"]))) if r.get("key") else None
    if says:
        for at, text in commits:  # newest first
            if m := says.search(text):
                return m[1], at
    state = ("unknown", None)
    for text in looks:
        ended, busy = _last(ENDED, text), _last(AT_WORK, text)
        said = says.findall(text) if says else []
        if ended and (not busy or ended >= busy):
            state = (said[-1] if said else "ended", ended)
        elif busy and state[0] not in SAYS:
            state = ("at work", busy)
    return state


def ends(rows):
    """{box id: (outcome, when)} for these boxes."""
    commits = {root: _commits(root) for root in {r["root"] for r in rows}}
    here = cloud.chat_id()  # for an old record, which names no chat
    looks = {chat: _looks(chat) for chat in {r.get("chat") or here for r in rows}}
    return {r["id"]: _end(r, commits[r["root"]], looks[r.get("chat") or here].get(r["id"], []))
            for r in rows if r.get("id")}


def used(records):
    """{box id: [the log rows that rest on it]}."""
    out = {}
    for r in records or []:
        for sid in r.get("boxes") or []:
            out.setdefault(sid, []).append(r["task_id"])
    return out


SAID = {"done": "done {}", "red": "done {}, some tests red", "failed": "failed {}",
        "stopped": "stopped {} at its time limit, not all of it ran",
        "ended": "ended {}, without saying how",
        "at work": "still at work when last looked at, {}", "unknown": "no end seen"}


def line(end, rows=(), clock=time.localtime):
    """One box's end in words, with the log rows that rest on it."""
    what, at = end
    text = SAID[what].format(time.strftime("%m-%d %H:%M", clock(at)) if at else "")
    return text + (f"; used by {', '.join(rows)}" if rows else "")


def _partly(word, rows):
    """The labels that `word` is a part of, or that are its beginning where the label was cut to
    fit (the list shows a long one cut, and a lead types what it reads there or its own first
    words: three refusals on 2027-01-01)."""
    low = word.lower().rstrip(". ")
    if len(low) < PART:
        return []
    labels = dict.fromkeys(r.get("label") or "" for r in rows)
    return [x for x in labels if low in x.lower()
            or (x.endswith("...") and low.startswith(x[:-3].lower()))]


def _named(word, rows):
    """The ids `word` names: an id, the end of one, a label, or the name Claude gave a box, each
    in any case; else a part of one label. A label may be shared by a batch; a name counts only
    when one box has it."""
    low = word.lower()
    ids = [r["id"] for r in rows if word == r["id"]
           or (len(word) >= SHORT_ID and r["id"].endswith(word))
           or low == (r.get("label") or "").lower()]
    if ids:
        return ids
    named = [r["id"] for r in rows if low == (r.get("name") or "").lower()]
    if named:
        return named if len(named) == 1 else []
    part = _partly(word, rows)
    if len(part) != 1:
        return []
    print(f"mates: {word!r} is taken for the box {part[0]!r}", file=sys.stderr)
    return [r["id"] for r in rows if r.get("label") == part[0]]


def _refusal(word, rows):
    """Why `word` named no box: every box it could have meant, or the newest boxes with a label
    or name, so the next try can name one."""
    named = [r["id"] for r in rows if word.lower() == (r.get("name") or "").lower()]
    if len(named) > 1:
        ends = ", ".join(i[-SHORT_ID:] for i in named)
        return f"{len(named)} boxes are called {word!r}: {ends} (mates cloud lists them)"
    if len(part := _partly(word, rows)) > 1:
        return f"{word!r} is a part of {len(part)} labels: {'; '.join(part[:SHOWN])}"
    tip = (f"no box {word!r} was started here in the last 7 days: name its label, its id or the "
           f"last {SHORT_ID} characters of it (mates cloud lists them)")
    if not rows:
        return tip
    listing = ", ".join(
        f"{r['id'][-SHORT_ID:]} ({r.get('label') or r.get('name')})"
        if r.get("label") or r.get("name") else r["id"][-SHORT_ID:] for r in rows[:3])
    return f"{tip}; newest first: {listing}"


def note(a, rec, root):
    """Put the boxes of `log-route --boxes` into the row. An unknown name is refused; one with no
    end on hand is told, since the row then rests on a result nobody has seen."""
    rows = [r for r in cloud.boxes(root, chat=cloud.chat_id()) if r.get("id")]
    if not a.boxes:
        text = f"{a.summary} {a.checked or ''}"
        if SPEAKS_OF_BOXES.search(text) and any(time.time() - r["at"] < 2 * 86400 for r in rows):
            print("mates: does this row rest on cloud boxes? Name them: --boxes <label or id>,... "
                  "(mates cloud lists them)", file=sys.stderr)
        return
    ids = []
    words = [w.strip() for w in a.boxes.split(",") if w.strip()]
    if len(words) == 1 and words[0].lower() == "none":
        return  # the row rests on no box: nothing is stored, nothing is asked
    for word in words:
        ids += _named(word, rows) or cli.die(_refusal(word, rows))
    rec["boxes"] = list(dict.fromkeys(ids))
    state = ends([r for r in rows if r["id"] in rec["boxes"]])
    open_ = [i[-SHORT_ID:] for i in rec["boxes"] if state[i][0] in ("at work", "unknown")]
    if open_ and a.outcome != "started":
        print(f"mates: no end is on hand for {', '.join(open_)}: read each result (list_events, or "
              "git fetch its branch) before the row counts as proved", file=sys.stderr)


def day_lines(day, records=None):
    """One line per box started on `day` (UTC), for the retro: whose repo, what it ran, how it
    ended and which log rows rest on it."""
    every = cloud.boxes()
    rows = [r for r in reversed(every) if time.strftime("%Y-%m-%d", time.gmtime(r["at"])) == day]
    end, rests = ends(rows), used(records)
    out = []
    for r in rows:
        how = (line(end[r["id"]], rests.get(r["id"], ()), time.gmtime) if r.get("id")
               else "no box named yet")
        out.append(f"{time.strftime('%H:%M', time.gmtime(r['at']))} {Path(r['root']).name}: "
                   f"{cloud.telling(r, every, 200)} ({how})")
    return out
