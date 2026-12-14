"""Merge, sync and discard: how a Qwen pane's work reaches the lead's branch, or does not."""

import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

import cli
import gitsafe
import guard
import include


def _changed_paths(root, a, b):
    out = cli.git_lead(root, "diff", "--name-only", "-z", "--no-renames", a, b).stdout
    return {p for p in out.split("\0") if p}


def _lead_dirty(root):
    """Paths with uncommitted changes in the lead checkout (untracked included)."""
    recs = cli.git_lead(root, "status", "--porcelain=v1", "-z", "-uall").stdout.split("\0")
    paths, i = set(), 0
    while i < len(recs):
        rec = recs[i]
        if len(rec) > 3:
            paths.add(rec[3:])
            if rec[0] in "RC":  # a rename's source path follows
                i += 1
                if i < len(recs):
                    paths.add(recs[i])
        i += 1
    return paths


SUBJECT_MAX = 72


def commit_subject(n, summary):
    """`mates qwen-N: <first sentence of summary>`, cut at a word boundary to at most
    SUBJECT_MAX characters in all, with `…` when cut."""
    prefix = f"mates qwen-{n}: "
    text = " ".join((summary or "").split())
    text = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    room = SUBJECT_MAX - len(prefix)
    if len(text) > room:
        cut = text[:room - 1]
        if " " in cut and not text[room - 1].isspace():
            cut = cut.rsplit(" ", 1)[0]
        text = cut.rstrip(" ,;:-") + "…"
    return prefix + text


def merge(args):
    p = cli._parser("merge",
                    'mates merge N [--copy-back] [-m "<commit message>"] [--ack kind:path,...]')
    p.add_argument("n", type=int)
    p.add_argument("-m", dest="summary")
    p.add_argument("--copy-back", action="store_true",
                   help="copy Qwen's changed files into the checkout, uncommitted, "
                        "instead of a commit")
    p.add_argument("--ack", default="", help="flags the lead read and accepts, each kind:path (owner-side:Makefile, ...)")
    a = p.parse_args(args)
    root = cli._lead_root()
    state = cli._load(root)
    q = cli._qentry(state, a.n)
    task = q.get("task")
    if not task or not task.get("checked_tree"):
        cli.die(f"nothing checked on Qwen pane {a.n}: run mates check {a.n} -- <cmd> first")
    checked = task["checked_tree"]
    if task.get("send_check") and task.get("check_cmd") != task["send_check"]:
        cli.die(f"the check that passed ({task.get('check_cmd')}) is not the send check "
                f"({task['send_check']}); run mates check {a.n} to re-run it")
    if task.get("diffed_tree") != checked:
        cli.die(f"run mates diff {a.n} first: the lead must read the diff of exactly what merges")
    acked = {k.strip() for k in a.ack.split(",") if k.strip()}
    # By path, not kind: one ack for an expected Makefile must not cover a surprise .envrc
    # (owner rule, 2026-12-01).
    unacked = [f for f in guard.needs_ack(task.get("flags") or [], task.get("check_cmd")) if f not in acked]
    if unacked:
        cli.die("these files run as Wai (or instruct a lead) outside the sandbox once merged, or are tests "
                "a check without proof files ran: " + ", ".join(unacked[:20])
                + f". Read each in the diff, then name each one you read in mates merge {a.n} --ack "
                "kind:path,... (typed, not pasted: no ready-made line here, so a surprise file is not "
                "acked unread)")
    summary = a.summary.splitlines()[0] if a.summary else task.get("summary")
    if task.get("direct") and not a.summary:
        cli.die(f"this is Wai's own work with Qwen: mates merge {a.n} -m \"<summary>\"")
    if task.get("include_base") and not a.copy_back:  # a commit would hold the included files too
        cli.die(f"this task carried files in with --include: mates merge {a.n} --copy-back")
    detached = cli.git_lead(root, "symbolic-ref", "-q", "HEAD", check=False).returncode != 0
    if detached and not a.copy_back:
        cli.die("the lead checkout is not on a branch (detached HEAD); check out a branch first")
    base = task["base"]
    if cli._lead_head(root) != base:
        cli.die(f"lead moved: run mates sync {a.n}, then check again")
    message = a.summary or commit_subject(a.n, summary)
    if a.copy_back:
        commit = base  # the lead's HEAD stays; the worktree is reset to it below
        copied = _copy_back(root, state, q, a.n, include.base_of(task), checked)
    else:
        clash = sorted(_changed_paths(root, base, checked) & _lead_dirty(root))
        if clash:
            cli.die("the lead checkout has uncommitted changes in paths this merge touches: "
                    + ", ".join(clash[:10]))
        _stop_reply(root, state, q, a.n)  # the worktree is reset below: a running Qwen edits it
        try:
            commit = cli.git_lead(root, "commit-tree", checked, "-p", base, "-m", message)
            commit = commit.stdout.strip()
            cli.git_lead(root, "merge", "--ff-only", "-q", commit, attrs=base)
        except cli.GitError as e:
            cli.die(f"merge failed: {e}", 1)
    task["summary"] = summary  # merged: close the task, then log it, then tidy the worktree
    logged = dict(q)  # still holding the task, for the log line
    q["task"] = None
    now = time.time()  # the 30-minute idle clock restarts when a task ends

    def close(e):
        e["task"] = None
        e["idle_since"] = now
    # Closed before it is logged: a kill in between loses a log line, where the other order left the
    # task open on merged code (a re-merge made an empty duplicate commit and a second accepted line).
    cli._change(root, a.n, close, task_id=task["id"])
    cli._clear_brief(root, a.n)
    cli.log_attempt(root, logged, "accepted", qwen_share=100)
    cli._change(root, a.n, lambda e: e.update(lead_since=logged.get("lead_since")))
    if a.copy_back:
        print(f"copied back Qwen pane {a.n}'s work, not committed: "
              + (", ".join(copied) or "no files"))
    else:
        print(f"merged Qwen pane {a.n}: {commit[:12]} {message.splitlines()[0]}")
    try:
        rbase = include.base_of(task)
        now_tree = cli.snapshot(root, a.n, rbase)
        if now_tree != checked:
            ref = cli._keep(root, a.n, cli._snapshot_commit(root, a.n, rbase, now_tree,
                                                            "edits after the check (not merged)"))
            print(f"mates: Qwen worktree {a.n} changed after the check; those edits are kept on {ref}", file=sys.stderr)
        cli._reset_worktree(root, a.n, q["branch"], commit)
    except cli.GitError as e:
        print(f"mates: merged, but resetting Qwen worktree {a.n} failed ({e}); mates discard {a.n} tidies it",
              file=sys.stderr)
    cli.unload_if_idle(root, a.n)
    return 0


def _copy_back(root, state, q, n, rbase, checked):
    """Copy the checked snapshot's changes from `rbase` into the lead's checkout, uncommitted
    (owner decision, 2026-12-13); the paths. Dies, writing nothing, when a target file has the
    lead's own edits since the base."""
    try:
        plan = include.plan_copy_back(root, rbase, checked)
    except include.Refused as e:
        cli.die(f"copy-back refused: {e}; nothing was copied")
    _stop_reply(root, state, q, n)  # the worktree is reset after: a running Qwen would edit it
    try:
        include.copy_back(root, plan)
    except (OSError, cli.GitError) as e:
        cli.die(f"copy-back failed partway ({e}): some files may be written; "
                "the task is still open", 1)
    return [rel for rel, _, _ in plan]


def sync(args):
    p = cli._parser("sync", "mates sync N")
    p.add_argument("n", type=int)
    a = p.parse_args(args)
    root = cli._lead_root()
    state = cli._load(root)
    q = cli._qentry(state, a.n)
    task = q.get("task")
    if not task:
        cli.die(f"Qwen pane {a.n} has no open task")
    if task.get("include_base"):
        cli.die(f"a task sent with --include cannot sync: mates discard {a.n}, then send it again")
    base, lead = task["base"], cli._lead_head(root)
    if lead == base:
        print(f"nothing to sync: the lead is still at the task base {base[:12]}")
        return 0
    _stop_reply(root, state, q, a.n)  # the worktree is reset below: a running Qwen would edit the new one
    try:
        snap = cli._snapshot_commit(root, a.n, base, cli.snapshot(root, a.n, base), "snapshot for sync")
        r = cli.git_lead(root, "merge-tree", "--write-tree", "-z", "--name-only", "--no-messages",
                         f"--merge-base={base}", lead, snap, check=False, attrs=lead)
        if r.returncode == 1:
            paths = [x for x in r.stdout.split("\0")[1:] if x]
            print("conflict")
            for x in paths:
                print(x)
            return 1
        if r.returncode != 0:
            raise cli.GitError(r.stderr.strip())
        merged = r.stdout.split("\0")[0].strip()
    except cli.GitError as e:
        cli.die(f"sync failed: {e}", 1)
    try:  # Qwen's work is on a ref before anything is overwritten (a kill between the reset and the read-tree)
        kept = cli._keep(root, a.n, snap)
    except cli.GitError as e:
        cli.die(f"sync failed: {e}", 1)
    try:
        cli._reset_worktree(root, a.n, q["branch"], lead)
        _, admin, _ = gitsafe.dirs(root, a.n)
        with tempfile.TemporaryDirectory(prefix="mates-sync-index-") as tmp:
            idx = Path(tmp) / "index"
            shutil.copyfile(admin / "index", idx)  # matches the worktree, which is at `lead` now
            cli.git_safe(root, a.n, "read-tree", "-m", "-u", lead, merged, index=idx, attrs=lead)
    except cli.GitError as e:  # the worktree may be half-written now: the ref holds Qwen's work
        cli.die(f"sync failed after the reset ({e}); Qwen's work is kept on {kept}", 1)
    cli.git_lead(root, "update-ref", "-d", kept, check=False)  # it synced: the ref is not needed
    cli._change(root, a.n, lambda e: (e["task"].update(base=lead), cli._clear_review(e["task"])), task_id=task["id"])
    print(f"synced Qwen pane {a.n} onto {lead[:12]}; run mates check {a.n} -- <cmd> again")
    return 0


def keep_work(root, n, task, why="discarded"):
    """Keep Qwen worktree n's work (against the task base, else its HEAD) on a
    `refs/mates/discarded/` ref; returns the ref, or None when there is nothing."""
    head = None if task else cli.git_safe(root, n, "rev-parse", "HEAD").stdout.strip()
    base = include.base_of(task) if task else head
    tree = cli.snapshot(root, n, base)
    if tree == cli.git_lead(root, "rev-parse", f"{base}^{{tree}}").stdout.strip():
        return None
    ref = cli._keep(root, n, cli._snapshot_commit(root, n, base, tree, why))
    print(f"kept Qwen worktree {n}'s work on {ref}")
    return ref


STOP_ARM_S = 3.0  # after the first Escape, how long to wait for "esc again to interrupt"
STOP_S = 20  # after that, how long to wait for OpenCode to stop replying
STOP_POLL_S = 0.25


def _qwen_live(pane):
    return cli._tmux_out("display", "-p", "-t", pane, "#{" + cli.QWEN_LIVE + "}").strip() == "1"


def stop_pane(q, db, pane):
    """Stop the reply running in `pane` (discard, and wait after OpenCode's own continue);
    True once it reads not busy twice in a row. OpenCode needs two Escapes: the first only
    arms the interrupt (the footer then says "esc again to interrupt"), and a second press
    0.3 s after the first did not take on a real pane. So the second goes in once that footer
    shows, or after STOP_ARM_S, and only while the pane still reads busy (one press is
    enough when it was armed already); then up to STOP_S for the reply to stop."""
    cli._tmux_out("send-keys", "-t", pane, "Escape")
    second, quiet = time.time() + cli.STOP_ARM_S, 0  # cli's names: tests patch them
    end = second + cli.STOP_S
    while time.time() < end:
        lines = cli._screen(pane)
        if not cli.busy(q, db, pane, lines=lines):
            quiet += 1
            if quiet >= 2:
                return True
        else:
            quiet = 0
            if second and (cli.ESCAPE_AGAIN.search(cli._footer(lines, cli._box_border(lines))) or time.time() >= second):
                cli._tmux_out("send-keys", "-t", pane, "Escape")
                second = None
        time.sleep(STOP_POLL_S)
    return False


def _stop_reply(root, state, q, n):
    """Stop a busy Qwen before its worktree is reset (docs/bugs.md: one kept editing the reset
    tree for hours). Dies, changing nothing, if it keeps replying."""
    hit = cli._find(root, state, q)
    if hit is None or hit[1] == "failed":
        return
    pane = hit[0]
    if not _qwen_live(pane):
        return
    db = cli._db(root)
    if cli.busy(q, db, pane) and not stop_pane(q, db, pane):
        cli.die(f"Qwen pane {n} is still replying after two Escapes; restart it (mates remove {n}, then "
                f"mates add) before discarding")


def discard(args):
    p = cli._parser("discard", "mates discard N (--share P | --fixed --share P | --failed)")
    p.add_argument("n", type=int)
    p.add_argument("--failed", action="store_true")
    p.add_argument("--fixed", action="store_true",
                   help="you finished Qwen's work and merged it yourself: logged accepted-with-fixes")
    p.add_argument("--share", type=int, metavar="P",
                   help="the share (0-100) of the task Qwen completed, each part weighed by difficulty")
    p.add_argument("--withdrawn", action="store_true",
                   help="pulled for a cause outside Qwen (CPU load, a restart, a change of plan): needs --cause; "
                        "logged withdrawn, not a Qwen failure")
    p.add_argument("--cause", metavar="TEXT",
                   help="a short reason for the close (at most 120 characters)")
    a = p.parse_args(args)
    if sum((a.failed, a.fixed, a.withdrawn)) > 1:
        cli.die("--failed, --fixed and --withdrawn say different things: pick one")
    if a.withdrawn and not a.cause:  # the retro for 11-29: a task pulled for CPU load logged failed
        cli.die("--withdrawn needs --cause: what outside Qwen ended the task (CPU load, a restart, ...)")
    if a.fixed and a.share is None:
        cli.die("--fixed needs --share P: the share (0-100) of the task Qwen completed, weighed by difficulty")
    if a.share is not None and not 0 <= a.share <= 100:
        cli.die("--share is a percentage, 0 to 100")
    if a.cause and len(a.cause) > 120:
        cli.die(f"--cause is too long (must be at most 120 characters; got {len(a.cause)})")
    root = cli._lead_root()
    state = cli._load(root)
    q = cli._qentry(state, a.n)
    task = q.get("task")
    # A task never sent (no attempt: a probe, or opened and dropped) is logged `unsent`, not a Qwen
    # failure (the retro for 11-23: 7 such rows read as failures, with 0 attempts and 0 tokens).
    unsent = bool(task) and not task.get("attempts")
    if task and a.share is None and not a.failed and not unsent and not a.withdrawn:
        # The retro for 11-18: an escalation logged no share, and it was really Qwen's diff the lead
        # finished. Wai said yes to asking for the share on every discard.
        cli.die(f"mates discard {a.n} needs --share P: the share (0-100) of the task Qwen completed, weighed by "
                f"difficulty. If you finish Qwen's diff yourself, that is --fixed --share P (accepted-with-fixes, "
                f"not escalated); --failed if nothing of it is usable")
    # For --fixed, require that the lead has read Qwen's entire diff of the CURRENT snapshot,
    # same as for merge (retro 11-19/11-20: fixed closes that had not been fully read).
    current = None
    if a.fixed and task:
        try:
            current = cli.snapshot(root, a.n, include.base_of(task))
        except cli.GitError as e:
            cli.die(f"git failed on Qwen worktree {a.n}: {e}")
        if task.get("diffed_tree") != current:
            cli.die(f"run `mates diff {a.n}` to read the current diff in full before discarding with --fixed")
    _stop_reply(root, state, q, a.n)
    if task and not task.get("flags"):
        # Read Qwen's flags now: the reset below puts the worktree at the lead HEAD, and
        # Qwen's edits are gone from it by the time the row is logged.
        task["flags"] = cli.own_flags(root, a.n, task)
    try:
        keep_work(root, a.n, task)
        cli._reset_worktree(root, a.n, q["branch"], cli._lead_head(root))
    except cli.GitError as e:
        cli.die(f"discard failed: {e}", 1)
    if task and a.fixed:  # logged once the work is kept, so a failed discard logs nothing
        cli.log_attempt(root, q, "accepted-with-fixes", qwen_share=a.share, tree=current,
                        full_diff_read=True, cause=a.cause)
    elif unsent:
        cli.log_attempt(root, q, "unsent", cause=a.cause)
    elif task and a.withdrawn:
        cli.log_attempt(root, q, "withdrawn", cause=a.cause)
    elif task:
        cli.log_attempt(root, q, "failed" if a.failed else "escalated",
                        qwen_share=0 if a.failed else a.share, cause=a.cause)

    def apply(e):  # this task, the idle clock and the lead-token mark only
        if task and (e.get("task") or {}).get("id") == task["id"]:
            e["task"] = None
        e["idle_since"] = time.time()
        if "lead_since" in q:
            e["lead_since"] = q["lead_since"]
    cli._change(root, a.n, apply)
    cli._clear_brief(root, a.n)
    print(f"discarded Qwen pane {a.n}'s task; its worktree is at the lead HEAD")
    if task and a.fixed:
        print(f"now log your own part: mates log-route claude-self --for {task['id']} ...")
    cli.unload_if_idle(root, a.n)
    return 0

