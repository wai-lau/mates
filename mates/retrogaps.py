"""Stretches of a day with no log row while a lead was working: data for the daily retro."""
import datetime
import itertools
import json
import time
from pathlib import Path

import logremind
import session
from logrec import AUTO_EVENTS

GAP_HOURS = 4
# A stretch with less output than this is an open session, not unlogged work: on 2026-12-23 and 24
# the idle ones had 443 to 4,608 tokens and the rest 16,936 and up.
IDLE_TOKENS = 5000


def _stamp(ts):
    try:
        return datetime.datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return None


def _lead_work(repo, only=None, since=0):
    """[(epoch, output tokens)] of every reply in the repo's lead transcripts
    (~/.claude/projects/<key>/); with `only`, that one session's. A reply is written on several
    lines with the same id: counted once, at its largest count. Files last written before `since`
    are skipped unread."""
    replies = {}
    for f in (session.PROJECTS_DIR / session.repo_key(repo)).glob(f"{only or '*'}.jsonl"):
        try:
            if f.stat().st_mtime < since:
                continue
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"usage"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                        msg = d["message"]
                        t, mid, n = _stamp(d["timestamp"]), msg["id"], msg["usage"]["output_tokens"]
                    except (ValueError, KeyError, TypeError):
                        continue
                    if t is not None and isinstance(n, int):
                        at, most = replies.get(mid, (t, 0))
                        replies[mid] = (at, max(most, n))
        except OSError:
            continue
    return list(replies.values())


def _lead_repos():
    """{root: lead session id} of every repo whose saved mates state names a lead conversation
    and whose folder still exists (a lead that logged nothing all day still has one). Only that
    conversation counts there: another Claude session in the repo is not a mates lead."""
    roots = {}
    for path in session.STATE_DIR.glob("*.json"):
        try:
            st = json.loads(path.read_text())
            root, sid = st.get("root"), st.get("claude_session")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(root, str) and isinstance(sid, str) and Path(root).is_dir():
            roots[root] = sid
    return roots


def _reminders(repo, a, b):
    """When the lead of `repo` was reminded to log its work (logremind.py) between `a` and `b`."""
    out = []
    try:
        lines = (session.STATE_DIR.parent / "log-remind" / logremind.TOLD).read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            r = json.loads(line)
            if r["repo"] == repo and a < r["at"] < b:
                out.append(r["at"])
        except (ValueError, KeyError, TypeError):
            continue
    return out


def gap_lines(lines, day=None):
    """One line per stretch over GAP_HOURS between two log rows of a repo (same day) in which the
    repo's lead wrote at least IDLE_TOKENS: the lead worked and logged nothing. Each line says how
    much: the minutes with a reply in them, and the tokens written. With `day`
    (UTC), the stretches from the day's start to the first row and from the last row to its end
    count too, and so does every repo with mates state but no row that day. Rows mates writes by
    itself (a restart, an idle close, an unload) are not the lead's work; a restart is the whole
    machine's, whichever repo's row it is. The CEO chat has no lines: it routes and builds nothing,
    so it has no work to log."""
    by_repo, boots = {}, set()
    for r in lines:
        t = _stamp(r.get("ts"))
        if t is not None and r.get("event") == "restart":  # downtime, not a sign of logged work
            boots.add(t)
        elif t is not None and r.get("repo") and r.get("event") not in AUTO_EVENTS:
            by_repo.setdefault(r["repo"], []).append(t)
    edges, only, start = [], {}, 0
    if day:
        start = datetime.datetime.fromisoformat(day).replace(tzinfo=datetime.UTC).timestamp()
        edges = [start, start + 86400]
        for repo, sid in _lead_repos().items():
            if repo not in by_repo and Path(repo) != Path.home() / "src":
                by_repo[repo], only[repo] = [], sid
    out = []
    for repo, rows in sorted(by_repo.items()):
        ts = sorted(rows + edges)
        work = None
        for a, b in itertools.pairwise(ts):
            if b - a <= GAP_HOURS * 3600:
                continue
            if work is None:
                work = _lead_work(repo, only.get(repo), start)
            done = [(t, n) for t, n in work if a < t < b]
            tokens = sum(n for _, n in done)
            if tokens >= IDLE_TOKENS:
                minutes = len({t // 60 for t, _ in done})
                def hm(x):
                    if edges and x == edges[1]:
                        return "24:00"
                    return time.strftime("%H:%M", time.gmtime(x))
                out.append(f"{Path(repo).name}: no log rows {hm(a)}-{hm(b)} "
                           f"({(b - a) / 3600:.1f} h), in which the lead was active for "
                           f"{minutes} min and wrote {tokens / 1000:.0f}k tokens"
                           + "".join(f"; the machine restarted at {hm(t)}"
                                     for t in sorted(boots) if a < t < b)
                           + "".join(f"; reminded to log at {hm(t)}"
                                     for t in _reminders(repo, a, b)))
    return out
