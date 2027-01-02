"""The token count of a review that ran as a Claude process of its own (~/bin/pr-review-stamp): no
completion notice gives its chat the number, so 26 closes up to 2027-01-02 were "unmeasured". Its
transcript is on this machine, and its first message names the pull request and the commit."""
import json
import re
from datetime import datetime

import logrec
import session

FOLDERS = "*-pr-review-*-src/*.jsonl"  # the scratch checkout such a review runs in
ASKED = re.compile(r"\bpull request [\w.-]+/([\w.-]+)#(\d+) at head commit ([0-9a-f]{40})\b")
SLACK_S = 60  # the start row may come a moment after the review's own start
COUNTED = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
           "output_tokens")


def _at(line):
    return datetime.fromisoformat(line["timestamp"]).timestamp()


def _lines(f):
    for raw in f:
        try:
            yield json.loads(raw)
        except ValueError:  # the last line of one that was stopped
            continue


def _read(path, since):
    """{project, number, sha, tokens, began, wall} of one review begun after `since`, or None.
    tokens is the size of its last request and the reply, as a completion notice counts."""
    out = None
    with open(path, encoding="utf-8") as f:
        for d in _lines(f):
            if out is None and d.get("type") == "user":
                m = ASKED.search(str((d.get("message") or {}).get("content"))[:1000])
                if not m or _at(d) < since:
                    return None
                out = {"project": m[1].lower(), "number": m[2], "sha": m[3], "began": _at(d),
                       "tokens": 0, "wall": 0}
            elif out and d.get("type") == "assistant":
                if n := sum((d["message"].get("usage") or {}).get(k) or 0 for k in COUNTED):
                    out |= {"tokens": n, "wall": round(_at(d) - out["began"], 1)}
    return out if out and out["tokens"] else None


def count(start, close):
    """(tokens, seconds) of the review that the follower rows `start` and `close` are about, or
    None: the last one of that pull request begun since `start`, and at the commit a row names
    when one was. No match, no guess."""
    text = f"{start.get('review') or ''} {start.get('summary')} {close.get('summary')}"
    since = logrec.epoch(start.get("ts"))
    pr = re.search(r"([\w.-]*)#(\d+)\b", text)
    said = start.get("review") or "review" in text.lower()
    if not pr or since is None or not said:
        return None
    runs = []
    for path in session.PROJECTS_DIR.glob(FOLDERS):
        try:
            if path.stat().st_mtime >= since:
                runs.append(_read(path, since - SLACK_S))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    runs = [r for r in runs if r and r["number"] == pr[2]
            and (not pr[1] or r["project"] == pr[1].lower())]
    shas = re.findall(r"\b(?=\w*\d)[0-9a-f]{7,40}\b", text)
    runs = [r for r in runs if r["sha"].startswith(tuple(shas))] or runs if shas else runs
    if not runs:
        return None
    last = max(runs, key=lambda r: r["began"])
    return last["tokens"], last["wall"]
