"""mates housekeeping: open and remove Qwen panes, list them, and read or add to the log.

`add` and `remove` are the lead's (MATES_LEAD=1 or a Claude session, CLAUDECODE=1); `list` and
`log` also run for Wai.
`remove` is the only command that drops an entry from the state.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import boxends
import cli
import followerlog
import gitsafe
import layout
import logrec
import logwarn
import ownwork
import pie
import session
import subagents
import takeover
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
             _cut(r.get("summary")) + (f" (corrected: {_cut(r['correction'])})"
                                       if r.get("correction") else "")]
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


def follower_slots(h, now=None, root=None, starting=None):
    """`h` (usage.read) less the followers still open in EVERY repo. `open` is {repo name: [row
    id, ...]} of follower rows started in the last day and not closed; `max` is the switch's
    own number and
    `followers` what is left of it, never below 0 (the retro for 12-07: 8 followers were open
    across three repos against a max of 4, as each lead counted only its own). For repo `root`,
    while its chat does work it chose itself (`own`, ownwork.py), `kept` names the projects a slot
    is kept for, and `stop` says why that work may not go on at all (pie.py). A follower at work
    with no start row counts too (subagents.py)."""
    now = time.time() if now is None else now
    rows = logrec.open_followers(_records() or [], since=now - FOLLOWER_START_MAX_AGE_S)
    ids = {}
    for r in rows:  # the ids, so a lead can close a start whose close was dropped
        ids.setdefault(Path(r.get("repo") or "?").name, []).append(r.get("task_id") or "?")
    for name, n in subagents.unlogged([r.get("repo") for r in rows], starting).items():
        ids.setdefault(name, []).extend(["no start row"] * n)
    h = dict(h, open=dict(sorted(ids.items(), key=lambda kv: (-len(kv[1]), kv[0]))))
    if h.get("followers") is not None:
        h["max"] = h["followers"]
        work = ownwork.mine(root)  # None: what the owner asked for, never held back
        h["own"], h["own_work"] = work and work["what"], work
        mine, h["stop"] = pie.place(work, root) if work else (None, None)
        h["kept"] = pie.kept_for(root, mine, {r.get("repo") or "/" for r in rows}) if work else []
        h["followers"] = max(0, h["max"] - sum(map(len, ids.values())) - len(h["kept"]))
        if h["stop"]:
            h["followers"] = 0
    return h


def _refuse_follower_start(model, root):
    """A follower start is refused, nothing logged, without --model or with no slot free across
    every repo (follower_slots: off, day 1, a full window, or every slot taken by open starts)."""
    if not model:
        cli.die("a follower start needs --model NAME (the follower's model, such as haiku, "
                "sonnet or opus); nothing logged")
    slots = follower_slots(usage.read(), root=root, starting=root)
    why = usage.closed_why(slots)
    if slots.get("own"):
        ownwork.asks(os.environ.get("CLAUDE_CODE_SESSION_ID"), why is not None)
    if why is not None:
        # only when open starts hold the slots does closing a finished one help
        stale = followerlog.stale_starts(_records() or []) if slots.get("on") else ""
        cli.die(f"no Claude follower may start now ({why}); nothing logged. Give this work to "
                f"Qwen or do it yourself (mates followers).{stale}", 1)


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


from logwarn import (  # noqa: E402 (moved)
    _close_tokens,
    _warn_back_to_back,
    _warn_own_unchecked,
    _warn_unchecked,
)

WHY = ("visual", "no-check", "look-only", "load", "few-line", "design", "claude-first",
       "owner-rule", "ops")
LONG_WINDOW_S = 3600  # a self row measuring more than this likely holds other, unlogged work


NO_CREDIT = 'Add no author, credit or attribution lines: no Co-Authored-By, no "written by", no README credit.'


def with_check(text, check):
    """The brief with a `Check:` line for `check`, unless there is none or the brief already ends with one."""
    if not check or (text.strip().splitlines() or [""])[-1].startswith("Check:"):
        return text
    return text + "\n\nCheck: " + check


def warn_missing_check_files(root, base, cmd):
    """Warn (stderr) about each file path in a send's --check that is not on the base commit: a check
    red only because its file is missing is red for the wrong reason."""
    for tok in (t.strip("();&|\"'") for t in cmd.split()):
        if tok[:1] in "-$" or not ("/" in tok or tok.endswith((".py", ".sh", "js", ".ts"))):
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
                                      '[--model NAME] [--worker-tokens N] '
                                      '[--for TASK_ID [--share P]] '
                                      '[--resumes ID] [--boxes LABEL|ID,...] '
                                      '[--checked "<the check you ran>"] '
                                      f"[--why {'|'.join(WHY)}]")
    p.add_argument("route", choices=sorted(logrec.ROUTES - {"qwen", "runtime", "pane"}))  # those come from their commands
    p.add_argument("summary")
    p.add_argument("reason")
    p.add_argument("--outcome", choices=sorted(logrec.OUTCOMES), default="accepted")
    p.add_argument("--model", help="the follower's model (a follower start needs it; a close "
                   "without it takes the start's)")
    p.add_argument("--worker-tokens", type=int, help="the follower's own tokens (from its completion notice)")
    p.add_argument("--tokens-why", type=str.strip, help="why a follower close has no token count")
    p.add_argument("--for", dest="for_task",
                   help="the Qwen task id this takeover finishes, or the started row this closes; "
                   "none: a self row right after a merge that is not a fix to it")
    p.add_argument("--share", type=int, metavar="P", help="with --for a merged Qwen task you then "
                   "fixed: the share (0-100) of it Qwen completed, put into its row")
    p.add_argument("--resumes", metavar="ID",
                   help="with --outcome started: the start row of the follower run this resumes")
    p.add_argument("--checked", type=str.strip, help="the check you ran yourself before this "
                   "row, on a follower's work (its own report is a claim) or your own")
    p.add_argument("--why", choices=WHY, help="the routing reason, from a short list "
                   "(claude-first: only while `mates followers` says Claude first; "
                   "owner-rule: the owner allows no Qwen for this repo or this work; ops: a "
                   "release, a service step, noting the owner's answer)")
    p.add_argument("--boxes", help="the cloud boxes this row rests on: labels or ids, by comma")
    a = p.parse_args(args)
    task_id = uuid.uuid4().hex[:12]
    root = cli._lead_root()
    if Path(root) == Path.home().resolve():  # the retro for 11-25: a hosaka row logged as the home folder
        print("mates: this row's repo is your home folder (the dotfiles repo): the lead runs outside its project; "
              "run log-route from the project's repo (or set MATES_ROOT)", file=sys.stderr)
    recs = _records() or []
    mine = [r for r in recs if r.get("repo") == root]
    takeover.check(a, root, mine)
    if a.resumes:
        followerlog.check_resumes(a, mine)
    if a.route == "claude-subagent" and a.outcome == "started":
        _refuse_follower_start(a.model, root)
    if a.resumes:  # after the refusals: it speaks of the row this start writes
        followerlog.warn_unlogged_rework(mine, a.resumes)
    if a.route == "claude-subagent" and a.outcome != "started" and a.for_task:
        followerlog.refuse_second_close(recs, a.for_task)
        followerlog.warn_other_task(a.summary, followerlog.start_row(recs, a.for_task))
    if a.outcome != "started" and not a.for_task:
        # A follower logs `started` at launch and its close names that row (the retro for 11-18: 4
        # followers were logged accepted at launch and again on merge, so each counted twice).
        closed = {r.get("for_task") for r in mine}
        open_ = [r["task_id"] for r in mine if r.get("route") == a.route and r.get("outcome") == "started"
                 and r.get("task_id") not in closed]
        if open_:
            cli.die(f"{a.route} rows started and not closed: {', '.join(open_)}. If this row closes one, "
                    f"add --for <its id>; log-route --outcome started for a new one")
    logwarn.warn_unfinished(a, task_id)
    logwarn.explain_owner_rule(a, root)
    if a.route == "claude-subagent" and a.outcome != "started":
        _warn_unchecked(a)
    elif a.route == "claude-self":
        _warn_own_unchecked(a)
        logwarn.warn_tests_kept(a, root, mine)
    rec = {"repo": root, "task_id": task_id, "summary": a.summary, "route": a.route,
           "reason": a.reason, "outcome": a.outcome}
    if a.model:
        rec["model"] = a.model
    if a.for_task:
        rec["for_task"] = a.for_task
    if a.resumes:
        rec["resumes"] = a.resumes
    if a.checked:
        rec["checked"] = a.checked
    boxends.note(a, rec, root)
    if a.worker_tokens is not None:
        rec["worker_tokens"] = a.worker_tokens
    if a.route == "claude-subagent" and a.outcome != "started" and a.for_task and any(
            r.get("task_id") == a.for_task and r.get("outcome") == "started" for r in recs):
        _close_tokens(rec, a.worker_tokens, a.tokens_why)
        followerlog.mark_resumed(rec, recs, a.for_task)
        _close_model(rec, recs, a.for_task)
    elif a.tokens_why:
        print("mates: --tokens-why goes with a follower close (--for its start) that has no "
              "--worker-tokens; not logged", file=sys.stderr)
    if a.why:
        rec["why"] = a.why
        logwarn.refuse_claude_first(a, root, mine, WHY)
    elif a.route in ("claude-self", "claude-subagent"):
        print(f"mates: add --why <{'|'.join(WHY)}> to name the routing reason", file=sys.stderr)
    if mine and mine[-1].get("summary") == a.summary:
        print("mates: this row's summary repeats the previous row's; log each task with its own summary",
              file=sys.stderr)
    if a.route in ("claude-self", "claude-subagent"):  # a self row may say followers were off
        rec["followers"] = followerlog.switch_now(root)
        logwarn.warn_kept_from_followers(a, task_id, rec["followers"])
        if cli.loadguard.qwen_never(root):
            rec["no_qwen"] = True
    # the lead's work since this repo's last log line; a takeover's since the line before its Qwen
    # task closed, since the lead fixes Qwen's diff before the discard (4 rows logged 0 on 11-18)
    since = logrec.last_ts(cli.LOG, root, skip_close_of=a.for_task)
    soon = since is not None and time.time() - since < 30
    # a follower close measured from its own start row spans the follower's run, not other work
    own_start = a.route == "claude-subagent" and a.for_task and since is not None \
        and any(r.get("task_id") == a.for_task and r.get("outcome") == "started"
                and r.get("ts") == time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since))
                for r in _records() or [])
    if a.route in ("claude-self", "claude-subagent") and since is not None and not own_start \
            and time.time() - since > LONG_WINDOW_S:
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
    takeover.record_fix(a, root)
    return 0
