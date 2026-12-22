"""Stretches of a day with no log row while a lead was working: data for the daily retro."""
import datetime
import itertools
import json
import time
from pathlib import Path

import session

GAP_HOURS = 4


def _stamp(ts):
    try:
        return datetime.datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return None


def _lead_times(repo, only=None, since=0):
    """Epoch times of every message in the repo's lead transcripts (~/.claude/projects/<key>/);
    with `only`, that one session's. Files last written before `since` are skipped unread."""
    times = []
    for f in (session.PROJECTS_DIR / session.repo_key(repo)).glob(f"{only or '*'}.jsonl"):
        try:
            if f.stat().st_mtime < since:
                continue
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


AUTO_EVENTS = {"restart", "idle-close", "windows-unload"}  # mates' own rows, not the lead's work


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


def gap_lines(lines, day=None):
    """One line per stretch over GAP_HOURS between two log rows of a repo (same day) in which the
    repo's lead conversation still has messages: the lead worked and logged nothing. With `day`
    (UTC), the stretches from the day's start to the first row and from the last row to its end
    count too, and so does every repo with mates state but no row that day. Rows mates writes by
    itself (a restart, an idle close, an unload) are not the lead's work."""
    by_repo, boots = {}, {}
    for r in lines:
        t = _stamp(r.get("ts"))
        if t is not None and r.get("event") == "restart":  # downtime, not a sign of logged work
            boots.setdefault(r.get("repo"), []).append(t)
        elif t is not None and r.get("repo") and r.get("event") not in AUTO_EVENTS:
            by_repo.setdefault(r["repo"], []).append(t)
    edges, only, start = [], {}, 0
    if day:
        start = datetime.datetime.fromisoformat(day).replace(tzinfo=datetime.UTC).timestamp()
        edges = [start, start + 86400]
        for repo, sid in _lead_repos().items():
            if repo not in by_repo:
                by_repo[repo], only[repo] = [], sid
    out = []
    for repo, rows in sorted(by_repo.items()):
        ts = sorted(rows + edges)
        active = None
        for a, b in itertools.pairwise(ts):
            if b - a <= GAP_HOURS * 3600:
                continue
            if active is None:
                active = _lead_times(repo, only.get(repo), start)
            if any(a < t < b for t in active):
                def hm(x):
                    if edges and x == edges[1]:
                        return "24:00"
                    return time.strftime("%H:%M", time.gmtime(x))
                out.append(f"{Path(repo).name}: no log rows {hm(a)}-{hm(b)} "
                           f"({(b - a) / 3600:.1f} h) "
                           "while the lead was active"
                           + "".join(f"; the machine restarted at {hm(t)}"
                                     for t in sorted(boots.get(repo, [])) if a < t < b))
    return out
