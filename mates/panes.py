"""mates housekeeping: open and remove Qwen panes, list them, and read or add to the log.

`add` and `remove` are the lead's (MATES_LEAD=1 or a Claude session, CLAUDECODE=1); `list` and
`log` also run for Wai.
`remove` is the only command that drops an entry from the state.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import cli
import gitsafe
import layout
import logrec
import session
import usage
from gitsafe import GitError, git_lead

NO_ROOM = "no room for another Qwen pane: widen the window or close a pane"
SUMMARY_MAX = 50  # table cells are cut here


def _table(headers, rows):
    rows = [[str(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    for r in [list(headers), *rows]:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=False)).rstrip())


def _cut(text, n=SUMMARY_MAX):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _open_panes(root, state):
    """{pane_id: n} for the Qwen panes that are open now; an open entry whose pane Wai
    closed is marked closed (session.closed_by_wai; in `state` only: the caller saves)."""
    found = {}
    for q in state["qwens"]:
        if q.get("closed"):
            continue
        hit = session.find_pane(root, q["n"])
        if hit is not None:
            found[hit[0]] = q["n"]
        elif session.closed_by_wai(root, q["n"]):
            q["closed"] = True
    return found


# --- add, remove -----------------------------------------------------------------------

def add(args):
    p = cli._parser("add", "mates add")
    p.add_argument("--despite-load", action="store_true",
                   help="open it although the machine lacks room for Qwen (logged)")
    a = p.parse_args(args)
    root = cli._lead_root()
    # no new Qwen without room for it (Wai, 2026-12-13)
    cli._load_guard(root, a.despite_load, "add")
    state = cli._load(root)
    lead = session.find_lead(root) or cli.die(
        "there is no mates lead pane for this repo (run mates start from this Claude session, or start it with mates)")
    found = _open_panes(root, state)
    try:  # the Qwen panes top to bottom, so the new one opens below the bottom one
        order = [w["pane"] for w in layout.pane_widths(found)]
    except RuntimeError:
        order = sorted(found.values())
    by_n = {n: pid for pid, n in found.items()}
    column = [by_n[n] for n in order if n in by_n]
    closed = sorted((q for q in state["qwens"] if q.get("closed") and not q.get("hand")), key=lambda q: q["n"])
    q = closed[0] if closed else cli._entry(root, max((x["n"] for x in state["qwens"]), default=0) + 1)
    cmd = cli.qwen_cmd(q["worktree"], None, state.get("runtime"), root)
    try:  # split first: on NoRoom nothing has changed (the pane starts in root; qwen_cmd cds)
        pane = layout.split(layout.split_qwen(lead, column, root, cmd))
    except layout.NoRoom:
        cli.die(NO_ROOM, 1)
    try:
        session.ensure_worktree(root, q["n"])
        session.tag_pane(pane, root, q["n"])
    except (RuntimeError, OSError, subprocess.CalledProcessError) as e:
        subprocess.run([layout.TMUX, "kill-pane", "-t", pane], capture_output=True)
        cli.die(f"cannot open Qwen pane {q['n']}: {getattr(e, 'stderr', None) or e}", 1)
    cli.release_pane(pane)
    q.update(closed=False, closed_idle=False, closed_load=False, idle_since=time.time(), opencode_session=None,
             runtime=state.get("runtime"))
    if q not in state["qwens"]:
        state["qwens"].append(q)
    cli.save_state(root, state)

    # Even out the Qwen panes' heights in their column (owner rule, 2026-11-16: split the Qwen panes
    # horizontally, not vertically).
    try:
        resizes, warning = layout.even_qwen_panes({lead: "lead", **found, pane: q["n"]})
    except RuntimeError as e:
        resizes, warning = [], f"mates: could not even out the Qwen panes: {e}"
    for argv in resizes:
        layout._tmux(*argv)
    if warning:
        print(warning, file=sys.stderr)
    print(f"opened Qwen pane {q['n']} ({pane}) in {q['worktree']}")
    return 0


def _remove_folder(root, n):
    """Remove Qwen worktree n's folder and its git entry. `--force`: dirtiness was
    checked first through git_safe, and without it git would run `git status` in
    Qwen's folder. A folder git does not know (a leftover) goes with rmtree: Qwen
    panes run as Wai, so Wai owns every file in it."""
    wt = gitsafe.worktree(root, n)
    git_lead(root, "worktree", "remove", "--force", str(wt), check=False)
    if wt.is_symlink():
        wt.unlink()
    elif wt.exists():
        shutil.rmtree(wt)
    git_lead(root, "worktree", "prune")


def _close_pane(root, state, q):
    """Kill entry q's pane (if open) and save the entry closed: from here Qwen cannot
    change the worktree, and if a later step refuses, `mates add` reopens it as it is."""
    hit = session.find_pane(root, q["n"])
    if hit:
        r = subprocess.run([layout.TMUX, "kill-pane", "-t", hit[0]], capture_output=True, text=True)
        if r.returncode != 0:
            cli.die(f"tmux kill-pane {hit[0]} failed: {r.stderr.strip()}", 1)
    q["closed"] = True
    cli.save_state(root, state)
    return hit


def remove(args):
    p = cli._parser("remove", "mates remove N [--force]")
    p.add_argument("n", type=int)
    p.add_argument("--force", action="store_true")
    a = p.parse_args(args)
    root = cli._lead_root()
    state = cli._load(root)
    q = cli._qentry(state, a.n)
    task = q.get("task")
    if task and not a.force:  # state only: nothing Qwen does changes this
        cli.die(f"Qwen pane {a.n} has an open task: mates merge {a.n} or mates discard {a.n} first "
                f"(or mates remove {a.n} --force)")
    # The pane goes first, so the clean check and the snapshot see the worktree's final files.
    hit = _close_pane(root, state, q)
    closed = f"its pane {hit[0]} is closed; " if hit else ""
    wt = gitsafe.worktree(root, a.n)
    dirty, readable = [], True
    if wt.exists() or wt.is_symlink():
        try:
            dirty = cli.worktree_dirty(root, a.n)
        except GitError as e:
            readable = False
            if not a.force:
                cli.die(f"cannot read Qwen worktree {a.n} ({e}); {closed}mates remove {a.n} --force "
                        "deletes it with no snapshot")
    if dirty and not a.force:
        cli.die(f"Qwen worktree {a.n} has work not merged ({', '.join(dirty[:10])}); {closed}mates add reopens "
                f"it as it is, or mates remove {a.n} --force (keeps a snapshot ref)")
    try:
        if a.force and readable and wt.exists():
            cli.keep_work(root, a.n, task, "removed")
        if task:
            cli.log_attempt(root, q, "failed")
            q["task"] = None
            cli.save_state(root, state)
        ref = f"refs/heads/{q['branch']}"
        head = git_lead(root, "rev-parse", "-q", "--verify", ref, check=False).stdout.strip()
        if head and git_lead(root, "merge-base", "--is-ancestor", head, "HEAD", check=False).returncode != 0:
            print(f"kept {q['branch']}'s commits the lead lacks on {cli._keep(root, a.n, head)}")
        _remove_folder(root, a.n)
        if head:
            git_lead(root, "branch", "-D", q["branch"])
    except GitError as e:
        cli.die(f"remove failed: {e}", 1)
    except OSError as e:
        cli.die(f"remove failed: cannot delete {wt}: {e}", 1)
    session.drop(root, a.n)
    cli._clear_brief(root, a.n)  # else a later pane n shows this one's old task (an 11-18 brief, seen 12-01)
    print(f"removed Qwen pane {a.n}: its pane, worktree and branch {q['branch']}")
    cli.unload_if_idle(root, a.n)
    return 0


# --- list --------------------------------------------------------------------------------

def list_(args):
    cli._parser("list", "mates list").parse_args(args)
    root = cli._lead_root()
    state = cli._load(root)
    rows = []
    for q in state["qwens"]:  # read-only: list never saves (I3: a list after a reboot kept nothing)
        hit = session.find_pane(root, q["n"])
        pane = "-" if hit is None else hit[0] + (" failed" if hit[1] == "failed" else "")
        if not gitsafe.worktree(root, q["n"]).exists():
            dirty = "no worktree"
        else:
            try:
                dirty = "yes" if cli.worktree_dirty(root, q["n"]) else "no"
            except GitError:
                dirty = "?"
        t = q.get("task")
        task = "-" if not t else f"{t['id']} " + _cut(t.get("summary") or "(Wai's own work)", 30)
        rows.append([q["n"], pane, q["branch"], dirty, task, t.get("attempts", 0) if t else "-",
                     q.get("opencode_session") or "-", "yes" if q.get("closed") else "no"])
    _table(["n", "pane", "branch", "dirty", "open task", "attempts", "OpenCode session", "closed"], rows)
    return 0


# --- the log -----------------------------------------------------------------------------

def _records():
    return logrec.records(cli.LOG)


def log(args):
    p = argparse.ArgumentParser(prog="mates log", usage="mates log [--repo [PATH]] [--route R] [--outcome O]")
    p.add_argument("--repo", nargs="?", const="", help="this repo, or PATH")
    p.add_argument("--route", choices=sorted(logrec.ROUTES))
    p.add_argument("--outcome", choices=sorted(logrec.OUTCOMES))
    a = p.parse_args(args)
    repo = None
    if a.repo is not None:
        repo = str(Path(a.repo).resolve()) if a.repo else cli._lead_root()
    recs = _records()
    if recs is None:
        print(f"mates: no log yet ({cli.LOG})", file=sys.stderr)
        return 0
    rows = [[r.get("ts", ""), Path(r.get("repo", "")).name, r.get("task_id", ""), r.get("route", ""),
             r.get("outcome", ""), r.get("attempts", ""), "-" if r.get("pane") is None else r["pane"],
             _cut(r.get("summary"))]
            for r in recs
            if (repo is None or r.get("repo") == repo) and (a.route is None or r.get("route") == a.route)
            and (a.outcome is None or r.get("outcome") == a.outcome)]
    _table(["ts", "repo", "task", "route", "outcome", "attempts", "pane", "summary"], rows)
    # every repo's, as they share the slots, and with no age limit (follower_slots counts only
    # the last 24 h), so a dropped follower's start can still be closed
    open_ = _open_followers(recs)
    if open_:
        print(f"follower rows started and not closed, in every repo: {', '.join(open_)}")
    return 0


def _open_followers(rows):
    """"<repo> <id>" of each follower `started` row in `rows` that no later row closes
    (for_task)."""
    return [f"{Path(r.get('repo') or '?').name} {r['task_id']}"
            for r in logrec.open_followers(rows)]


# A follower start older than this no longer holds a slot in `mates followers`: a close that was
# never logged would otherwise block a slot forever. `mates log` still lists such a row as open.
FOLLOWER_START_MAX_AGE_S = 24 * 3600


def follower_slots(h, now=None):
    """`h` (usage.read) less the followers still open in EVERY repo. `open` is {repo name: [row
    id, ...]} of follower rows started in the last day and not closed; `max` is the switch's
    own number and
    `followers` what is left of it, never below 0 (the retro for 12-07: 8 followers were open
    across three repos against a max of 4, as each lead counted only its own)."""
    now = time.time() if now is None else now
    rows = logrec.open_followers(_records() or [], since=now - FOLLOWER_START_MAX_AGE_S)
    ids = {}
    for r in rows:  # the ids, so a lead can close a start whose close was dropped
        ids.setdefault(Path(r.get("repo") or "?").name, []).append(r.get("task_id") or "?")
    h = dict(h, open=dict(sorted(ids.items(), key=lambda kv: (-len(kv[1]), kv[0]))))
    if h.get("followers") is not None:
        h["max"] = h["followers"]
        h["followers"] = max(0, h["max"] - len(rows))
    return h


def _close_tokens(rec, tokens):
    """A follower's close always carries worker_tokens: the number, or "unmeasured" when none was
    given, or 0 for accepted work, which must have used some (the retros for 12-07 and 12-15). A
    follower that failed or was withdrawn may never have run, so its 0 stands."""
    zero = tokens == 0 and rec["outcome"].startswith("accepted")
    if tokens is None or zero:
        rec["worker_tokens"] = "unmeasured"
        print(f"mates: {'--worker-tokens 0' if zero else 'no --worker-tokens'} on this follower "
              'close, so it is logged "unmeasured"; take the number from the follower\'s '
              "completion notice (total tokens) and pass --worker-tokens N", file=sys.stderr)


def _refuse_follower_start(model):
    """A follower start is refused, nothing logged, without --model or with no slot free across
    every repo (follower_slots: off, day 1, a full window, or every slot taken by open starts)."""
    if not model:
        cli.die("a follower start needs --model NAME (the follower's model, such as haiku, "
                "sonnet or opus); nothing logged")
    why = usage.closed_why(follower_slots(usage.read()))
    if why is not None:
        cli.die(f"no Claude follower may start now ({why}); nothing logged. Give this work to "
                "Qwen or do it yourself (mates followers)", 1)


def _close_model(rec, recs, start_id):
    """A follower's close takes its start's model when it gives none, and warns when it names
    another one."""
    start = next((r for r in recs if r.get("task_id") == start_id and r.get("outcome") == "started"
                  and r.get("route") == "claude-subagent"), None)
    model = (start or {}).get("model")
    if not model:
        return
    if "model" not in rec:
        rec["model"] = model
    elif rec["model"] != model:
        print(f"mates: this close says --model {rec['model']}, but its start {start_id} was "
              f"logged with --model {model}; check which model the follower ran", file=sys.stderr)


def _warn_unchecked(a):
    """One line when a follower close names no check the lead ran and is accepted or passes on a
    claim (one accepted that way turned out to have two blockers)."""
    if a.checked:
        return
    if hit := re.search(r"\bclaim(?:s|ed)\b", a.summary, re.I):
        print(f'mates: this follower close says "{hit[0]}": a claim is not a check; '
              'name one you ran yourself with --checked "<the check you ran>"', file=sys.stderr)
    elif a.outcome == "accepted":
        print("mates: this accepted follower close names no check you ran; run one and name it "
              'with --checked "<the check you ran>"', file=sys.stderr)


def _warn_back_to_back(lead_tokens):
    """A row under 30 s after the previous one; with no lead tokens of its own (0, or the cost
    fields empty), say that the previous row took the whole window."""
    if not lead_tokens:
        print("mates: this row comes under 30 s after the previous one and got 0 lead tokens: the "
              "previous row took the whole window. Log each task when it ends, not in a batch",
              file=sys.stderr)
        return
    print("mates: this row comes under 30 s after the previous one; log each task when it ends, "
          "not in a batch (the lead's tokens are measured since the previous row)", file=sys.stderr)


WHY = ("visual", "no-check", "look-only", "load", "few-line", "design", "claude-first")
LONG_WINDOW_S = 3600  # a self row measuring more than this likely holds other, unlogged work


def _followers_now():
    """The `mates followers` switch as a follower row records it: on, off or endgame, and the day
    (1-7) of the usage week (the retro for 11-18 could not tell whether two followers were allowed)."""
    h = usage.read()
    rec = {"state": "endgame" if h.get("endgame") else "on" if h.get("on") else "off", "day": h.get("day")}
    if h.get("followers") is not None:
        rec["max"] = h["followers"]  # how many could run at once
    # the retro for 12-10 could not tell whether Claude-first was in force for a follower row
    if h.get("claude_first") is not None:
        rec["claude_first"] = h["claude_first"]
    if isinstance(h.get("left"), (int, float)):
        rec["under_pace"] = round(h["left"], 1)  # % of the week's usage under the pace line
    if "why" in h:
        rec["why"] = h["why"]
    return rec


NO_CREDIT = 'Add no author, credit or attribution lines: no Co-Authored-By, no "written by", no README credit.'


def with_check(text, check):
    """The brief with a `Check:` line for `check`, unless there is none or the brief already ends with one."""
    if not check or (text.strip().splitlines() or [""])[-1].startswith("Check:"):
        return text
    return text + "\n\nCheck: " + check


def warn_missing_check_files(root, base, cmd):
    """Warn (stderr) about each file path in a send's --check that is not on the base commit: a check
    red only because its file is missing is red for the wrong reason."""
    for tok in cmd.split():
        if tok[0] in "-$" or not ("/" in tok or tok.endswith((".py", ".sh", ".js", ".mjs", ".ts"))):
            continue
        if cli.git_lead(root, "cat-file", "-e", f"{base}:{tok}", check=False).returncode != 0:
            print(f"mates: the check names {tok}, which is not on the base commit; it may be red only "
                  f"because that file is missing", file=sys.stderr)


def lead_transcript(root):
    """This lead's own transcript: the session Claude Code names in CLAUDE_CODE_SESSION_ID, found under
    ~/.claude/projects/; else the title lookup (session.transcript_path); None when neither is there."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if sid and all(c.isalnum() or c == "-" for c in sid):
        hits = sorted(session.PROJECTS_DIR.glob(f"*/{sid}.jsonl"))
        if hits:
            return hits[0]
    return session.transcript_path(root, session.load(root) or {})


def log_route(args):
    p = argparse.ArgumentParser(prog="mates log-route",
                                usage='mates log-route <route> "<summary>" "<reason>" [--outcome accepted|started|...] '
                                      '[--model NAME] [--worker-tokens N] [--for TASK_ID] '
                                      '[--checked "<the check you ran>"] '
                                      '[--why visual|no-check|look-only|load|few-line|design|claude-first]')
    p.add_argument("route", choices=sorted(logrec.ROUTES - {"qwen", "runtime", "pane"}))  # those come from their commands
    p.add_argument("summary")
    p.add_argument("reason")
    p.add_argument("--outcome", choices=sorted(logrec.OUTCOMES), default="accepted")
    p.add_argument("--model", help="the follower's model (a follower start needs it; a close "
                   "without it takes the start's)")
    p.add_argument("--worker-tokens", type=int, help="the follower's own tokens (from its completion notice)")
    p.add_argument("--for", dest="for_task",
                   help="the Qwen task id this takeover finishes, or the started row this one closes")
    p.add_argument("--checked", type=str.strip, help="the check you ran yourself on a follower's "
                   "work before this close (its own report is a claim)")
    p.add_argument("--why", choices=WHY, help="the routing reason, from a short list (claude-first: the "
                   "Claude-first rule while Claude usage is plentiful)")
    a = p.parse_args(args)
    task_id = uuid.uuid4().hex[:12]
    root = cli._lead_root()
    if Path(root) == Path.home().resolve():  # the retro for 11-25: a hosaka row logged as the home folder
        print("mates: this row's repo is your home folder (the dotfiles repo): the lead runs outside its project; "
              "run log-route from the project's repo (or set MATES_ROOT)", file=sys.stderr)
    if a.route == "claude-subagent" and a.outcome == "started":
        _refuse_follower_start(a.model)
    recs = _records() or []
    mine = [r for r in recs if r.get("repo") == root]
    if a.outcome != "started" and not a.for_task:
        # A follower logs `started` at launch and its close names that row (the retro for 11-18: 4
        # followers were logged accepted at launch and again on merge, so each counted twice).
        closed = {r.get("for_task") for r in mine}
        open_ = [r["task_id"] for r in mine if r.get("route") == a.route and r.get("outcome") == "started"
                 and r.get("task_id") not in closed]
        if open_:
            cli.die(f"{a.route} rows started and not closed: {', '.join(open_)}. If this row closes one, "
                    f"add --for <its id>; log-route --outcome started for a new one")
    if a.for_task:
        rows = [r for r in mine if r.get("task_id") == a.for_task and r.get("route") == "qwen"]
        if rows and rows[-1].get("outcome") == "escalated":
            print(f"mates: task {a.for_task} was logged escalated. When you finish Qwen's diff yourself, close it "
                  f"with mates discard N --fixed --share P instead (accepted-with-fixes)", file=sys.stderr)
    if a.outcome == "accepted" and "pending" in a.summary.lower():
        print("mates: an accepted close says pending; finish the review, then log it", file=sys.stderr)
    if a.route == "claude-subagent" and a.outcome != "started":
        _warn_unchecked(a)
    rec = {"repo": root, "task_id": task_id, "summary": a.summary, "route": a.route,
           "reason": a.reason, "outcome": a.outcome}
    if a.model:
        rec["model"] = a.model
    if a.for_task:
        rec["for_task"] = a.for_task
    if a.checked:
        rec["checked"] = a.checked
    if a.worker_tokens is not None:
        rec["worker_tokens"] = a.worker_tokens
    if a.route == "claude-subagent" and a.outcome != "started" and a.for_task and any(
            r.get("task_id") == a.for_task and r.get("outcome") == "started" for r in recs):
        _close_tokens(rec, a.worker_tokens)
        _close_model(rec, recs, a.for_task)
    if a.why:
        rec["why"] = a.why
    elif a.route in ("claude-self", "claude-subagent"):
        print(f"mates: add --why <{'|'.join(WHY)}> to name the routing reason", file=sys.stderr)
    if mine and mine[-1].get("summary") == a.summary:
        print("mates: this row's summary repeats the previous row's; log each task with its own summary",
              file=sys.stderr)
    if a.route == "claude-subagent":
        rec["followers"] = _followers_now()
    # the lead's work since this repo's last log line; a takeover's since the line before its Qwen
    # task closed, since the lead fixes Qwen's diff before the discard (4 rows logged 0 on 11-18)
    since = logrec.last_ts(cli.LOG, root, skip_close_of=a.for_task)
    soon = since is not None and time.time() - since < 30
    if a.route == "claude-self" and since is not None and time.time() - since > LONG_WINDOW_S:
        # the retro for 11-30: two rows each took 1.1M tokens of hours of unrelated, unlogged work
        rec["long_window"] = True
        print(f"mates: this row measures {(time.time() - since) / 3600:.1f} h of the lead's work since the previous "
              "row; if other work happened in between, log it first so this row counts only its own task",
              file=sys.stderr)
    transcript = lead_transcript(root)
    rec.update(session.lead_cost_fields(transcript, None, since or 0))
    if soon:
        _warn_back_to_back(rec.get("lead_tokens"))
        if not rec.get("lead_tokens"):
            rec["back_to_back"] = True  # a bare 0 reads as free work
    # Say how the lead's tokens were measured (the retros for 11-25 to 11-27: null, 0 and a
    # whole-session count all looked alike): since the previous row, since the session began, or not.
    rec["lead_measure"] = "unmeasured" if transcript is None else \
        "since the previous row" if since is not None else "since the session began"
    logrec.write(cli.LOG, rec)
    print(f"logged task {task_id}: {a.route} {a.outcome}")
    return 0
