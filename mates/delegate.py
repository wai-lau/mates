"""Send, wait and answer: the task-delegation commands to Qwen panes."""
import contextlib
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import cli
import fsutil
import include
import logrec
import panes
import session
import usage
from gitsafe import GitError, git_lead, git_safe


def cap_lock_path():
    """The one lock all leads on this machine take to count and reserve a Qwen task slot."""
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / "mates" / "task-cap.lock"


@contextlib.contextmanager
def _cap_lock():
    path = cli.cap_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _stamp_idle(root, n):
    """Restart the pane's idle clock now, so the reaper does not close it under a command."""
    cli._change(root, n, lambda e: e.update(idle_since=time.time()))


def _send_guards(a, root, state, q, db, pane, cap):
    """The refusals that must hold when send acts: the pane is not replying, is wide enough, has an
    empty input box, no other pane's task blocks it, and the worktree has no unmerged work. Send runs
    them before its base check (up to 30 minutes) and again after it."""
    if cli.busy(q, db, pane):
        cli.die(f"Qwen pane {a.n} is busy (OpenCode is replying); wait for it")
    # At most QWEN_TASK_CAP (3) open Qwen tasks machine-wide (owner decision, 2026-11-13; the one
    # model slot made each reply wait ~7.5 min with 5 panes). Open: a lead's task (not Wai's direct
    # work) on a pane not closed, in any repo's saved state. Re-sending an open task is free.
    if cap and (not q.get("task") or q["task"].get("direct")):
        holding = cli._open_qwen_tasks()
        if len(holding) >= cli.QWEN_TASK_CAP:
            cli.die(_cap_message(holding))
    cli._refuse_narrow(a.n, pane)
    cli._box_guard(a.n, pane, a.clear_box)
    if not state.get("parallel"):
        others = [o["n"] for o in state["qwens"] if o["n"] != a.n and o.get("task") and not o.get("closed")]
        if others:
            cli.die(f"pane {others[0]} has an open task and parallel is off: merge or discard it first")
    try:
        dirty = cli.worktree_dirty(root, a.n, (q.get("task") or {}).get("include_base") or "HEAD")
    except GitError as e:
        cli.die(f"cannot read Qwen worktree {a.n}: {e}")
    if dirty:
        cli.die(f"Qwen worktree {a.n} has work not merged ({', '.join(dirty[:10])}): "
                f"mates merge {a.n} or mates discard {a.n} first")


def _cap_message(holding):
    return (f"the Qwen task cap is reached ({cli.QWEN_TASK_CAP} open tasks: {', '.join(holding)}); "
            "merge or discard one first")


def send(args):
    p = cli._parser("send", 'mates send N --reason "<why Qwen>" [--files a,b] [--continue] [--check "<cmd>"] '
                            '[--include a.md,dir/] [--summary "<line>"] [--clear-box] '
                            '[--despite-load] "<text>"')
    p.add_argument("n", type=int)
    p.add_argument("--reason", required=True)
    p.add_argument("--summary", default=None)
    p.add_argument("--files", default="")
    p.add_argument("--continue", dest="cont", action="store_true")
    p.add_argument("--check", default=None)
    p.add_argument("--include", default=None,
                   help="files and folders to copy from the checkout into the worktree, "
                        "as the task's base")
    p.add_argument("--clear-box", action="store_true")
    p.add_argument("--despite-load", action="store_true",
                   help="send although the machine lacks room for Qwen (logged)")
    p.add_argument("text", nargs="+")
    a = p.parse_args(args)
    text = " ".join(a.text)
    if a.summary is not None and not 0 < len(a.summary) <= 120:
        cli.die("--summary must be one line of 1 to 120 characters")
    h = usage.read()
    root = cli._lead_root()
    if cli.loadguard.qwen_always(root):  # runs Qwen whenever it needs (owner decision, 2026-12-13)
        h = {}
    if h.get("claude_first") and not h.get("endgame"):
        # Claude first (owner rule, 2026-12-07): more than a day of Claude usage under the pace line
        cli.die(f"Claude first: {h['left']:.1f}% of the week's usage is under the pace line (more than a day), so "
                "give this task to a Claude subagent instead of Qwen (and hand over any open Qwen task: "
                "mates discard N --share P, then a subagent finishes it)")
    if h.get("endgame") and h.get("on"):
        # Turbo mode (owner rule, 2026-11-24: move all workloads out of Qwen into Claude subagents during
        # this time): the last hours before the weekly reset, unused Claude usage
        # is lost at the reset, so Claude subagents do the work Qwen would have done.
        cli.die(f"turbo mode: {h['to_reset'] / 3600:.1f} h to the weekly reset and Claude usage is under the "
                "pace line, so give this task to a Claude subagent instead of Qwen (and hand over any open "
                "Qwen task: mates discard N --share P, then a subagent finishes it)")
    cli._load_guard(root, a.despite_load, "send")
    if note := cli.loadguard.refit_if_squeezed():  # before the task: a reload refits
        print(f"mates: {note}")
    state = cli._load(root)
    q = cli._qentry(state, a.n)
    if q.get("hand"):
        cli.die(f"entry {a.n} is the hand-launched Qwen's worktree, not a pane: check, diff, merge or discard it")
    pane = cli._live_pane(root, state, q)
    _stamp_idle(root, a.n)  # before the base check, which can take 30 minutes
    db = cli._db(root)
    _send_guards(a, root, state, q, db, pane, cap=True)
    lead = cli._lead_head(root)
    inc_base = _includes(a, root, q, lead)
    if a.check:
        panes.warn_missing_check_files(root, lead, a.check)
        try:
            # the lead's files (and the included ones): the worktree may be behind
            tree = git_lead(root, "rev-parse", f"{inc_base or lead}^{{tree}}").stdout.strip()
            code, err = cli.run_check(root, state, a.n, tree, lead, a.check)
            err = err.strip()
        except GitError as e:
            cli.die(f"git failed on Qwen worktree {a.n}: {e}")
        except fsutil.UnsafeDir as e:
            cli.die(f"refusing to check: {e}")
        if code == 0:
            cli.die("the check passes on the base (it proves nothing); fix the check; with no red check, do it yourself")
        if code in (124, 126, 127) or "command not found" in err or "Executable doesn't exist" in err:
            cli.die(f"the check cannot run on the base ({err[-2000:]}); fix the check; with no red check, do it yourself")
        # pytest exit 4 (usage error, e.g. a file not found) and 5 (no tests collected), or their
        # messages: the check names a test that is not in the lead's commit, so it is not red on
        # the base, it does not exist there (and Qwen would write the test that defines done).
        if code in (4, 5) or "file or directory not found" in err or "no tests ran" in err:
            cli.die(f"the check cannot run on the base: it names a test that is not there ({err[-2000:]}); "
                    "the test file must be committed first; with no red check, do it yourself")
        print(f"check {a.check} failed on the base (exit {code}) — red on base; sending anyway")
        # Minutes passed: the pane may be gone, busy or typed in, and the worktree edited. Look again,
        # on the state as it is now, before anything is reset or pasted.
        state = cli._load(root)
        q = cli._qentry(state, a.n)
        pane = cli._live_pane(root, state, q)
        _stamp_idle(root, a.n)
        _send_guards(a, root, state, q, db, pane, cap=False)
    # Qwen cannot commit, so mates/qwen-N holds no work of its own: moving it to the lead HEAD is
    # the rebase. Anything on it the lead lacks is kept on a ref first.
    head = git_safe(root, a.n, "rev-parse", "HEAD").stdout.strip()
    if git_lead(root, "merge-base", "--is-ancestor", head, lead, check=False).returncode != 0:
        print(f"mates: {q['branch']} had commits the lead lacks; kept on {cli._keep(root, a.n, head)}", file=sys.stderr)
    cli._reset_worktree(root, a.n, q["branch"], lead)
    cli._unsafe(cli.clear_protocol, q["worktree"])
    if inc_base:
        include.place(root, a.n, inc_base, sorted(a.inc_files), q["branch"], lead)
    files = [f for f in a.files.split(",") if f]
    summary = a.summary or text.splitlines()[0][:120]
    before = session.opencode_session(q["worktree"], db)
    task = _reserve_task(root, a, q, lead, summary, files, before)
    if not a.cont:
        cli.paste(pane, "/new")  # a clean context per task (Task 0: works; the row comes with the message)
    cli._patch_task(root, a.n, task["id"], paste_ts=time.time())
    sent_text = panes.with_check(text, a.check)
    cli.paste(pane, cli._message(sent_text, q["worktree"]))
    cli._write_brief(root, a.n, sent_text)  # shown at the top of OpenCode's side panel
    sid = task["opencode_session"]
    if sid is None:
        deadline = time.time() + cli.SESSION_WAIT_S
        while True:
            found = session.opencode_session(q["worktree"], db)
            if found and found != before:
                sid = found
                cli._patch_task(root, a.n, task["id"], opencode_session=sid)
                break
            if time.time() >= deadline:
                print(f"mates: no new OpenCode session for pane {a.n} yet; mates wait keeps looking", file=sys.stderr)
                break
            time.sleep(cli.SESSION_POLL_S)
    print(f"sent to Qwen pane {a.n} (task {task['id']}, attempt {task['attempts']})")
    _log_sent(root, a.n, task, "send", sent_text)
    _log_started(root, a.n, task)
    cli._remind(a.n, task)
    return 0


def _includes(a, root, q, lead):
    """Read the --include files from the lead's checkout (a resend without --include carries the
    open task's again) and build their base commit; None when there are none. Sets a.includes
    (the names given), a.inc_files and a.inc_base for the task record."""
    old = q.get("task") or {}
    spec = a.include if a.include is not None else ",".join(old.get("includes") or [])
    try:
        a.inc_files = include.collect(root, spec) if spec else {}
        a.includes = [include.clean(s.strip()) for s in spec.split(",") if s.strip()]
        a.inc_base = include.build_base(root, a.n, lead, a.inc_files) if a.inc_files else None
    except include.Refused as e:
        cli.die(f"--include refused: {e}")
    except GitError as e:
        cli.die(f"--include failed: {e}")
    return a.inc_base


def _log_started(root, n, task):
    """The "started" row for a task just sent; the row that closes it (log_attempt) has the same task_id."""
    check = task.get("send_check")
    logrec.write(cli.LOG, {"repo": str(root), "task_id": task["id"], "summary": task.get("summary") or "",
                           "route": "qwen", "reason": task.get("reason"), "attempts": task.get("attempts", 0),
                           "outcome": "started", "pane": n, "send_check": check})


def sent_path(root, day):
    """mates' own record of the briefs and answers pasted to `root`'s Qwen panes on UTC `day`:
    the daily retro reads this, never Qwen's OpenCode database, which Qwen can write (owner
    decision, 2026-11-18). LOG is read when called, so tests' isolation covers it."""
    return cli.LOG.parent / "sent" / session.repo_key(str(root)) / f"{day}.jsonl"


def _log_sent(root, n, task, kind, text):
    """Append one line (owner-only file and folders) to the record for this UTC day."""
    now = time.gmtime()
    path = cli.sent_path(root, time.strftime("%Y-%m-%d", now))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    os.chmod(path.parent.parent, 0o700)
    if not path.exists():
        path.touch(mode=0o600)
    line = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", now),
        "repo": str(root),
        "n": n,
        "task_id": task["id"],
        "kind": kind,
        "text": text,
    }
    with path.open("a") as f:
        f.write(json.dumps(line) + "\n")


def _reserve_task(root, a, q, lead, summary, files, before):
    """Write the task into pane a.n's saved entry and return it: a new one, or the open one sent
    again (its last attempt logged as sent-back). A new task takes its slot under the machine-wide
    cap lock, counted again there: two leads sending at once each passed the count made minutes
    earlier (2026-11-17 review). Only this entry's task, opencode_session and lead_since are written."""
    def write(entry, task):
        def apply(e):
            e["task"] = task
            e["lead_since"] = task["attempt_ts"]  # this attempt's lead work counts from the send
            if before:
                e["opencode_session"] = before
        cli._change(root, a.n, apply)
        return task

    def attach(task):
        if a.cont:
            task["opencode_session"] = before
        if a.check:
            task.update(check_cmd=a.check, send_check=a.check, red_on_base=True)
        task.update(includes=a.includes, include_base=a.inc_base)  # a resend may clear them
        return task

    entry = cli._qentry(cli._load(root), a.n)  # the entry as it is now
    old = entry.get("task")
    if old and not old.get("direct"):  # the same task sent again: its last attempt is over
        cli.log_attempt(root, entry, "sent-back")
        now = time.time()
        old.update(summary=summary, reason=a.reason, files=files, base=lead, attempts=old["attempts"] + 1,
                   attempt_ts=now, paste_ts=now)
        cli._clear_review(old)
        return write(entry, attach(old))
    with _cap_lock():
        holding = cli._open_qwen_tasks()
        if len(holding) >= cli.QWEN_TASK_CAP:
            cli.die(_cap_message(holding))
        return write(entry, attach(cli._task(lead, summary=summary, reason=a.reason, files=files)))


def _patch_task(root, n, task_id, **fields):
    """Set fields on pane n's task in the saved state, if it is still task_id."""
    def apply(e):
        e["task"].update(fields)
        if "opencode_session" in fields:
            e["opencode_session"] = fields["opencode_session"]
    cli._change(root, n, apply, task_id=task_id)


def _quiet_s(worktree, db, since):
    """Seconds since OpenCode last wrote in any session of `worktree`, counted from `since` (the
    paste) at the earliest; 0 when there is no paste time and nothing was written."""
    last = session.last_activity(worktree, db)
    return 0.0 if last is None and not since else time.time() - max(last or 0, since)


def wait_lock_path(root, n):
    """The lock one `mates wait` holds on pane n of this repo while it waits."""
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / "mates" / f"wait-{session.repo_key(str(root))}-{n}.lock"


# Phone notifications through Wai's own ntfy server (~/src/notify; Wai, 2026-11-24, yes to
# "wire mates to notify you"): a question or a stuck pane wants her eye, a finished task is low
# priority. Fire and forget: never blocks or fails a mates command; nothing when `notify` is not
# installed or MATES_NO_NOTIFY is set (the tests).
NOTIFY_PRIORITY = {"question": "default", "done": "low", "stalled": "high", "dead": "high", "failed": "high"}


def _notify(root, n, word, text=""):
    exe = shutil.which("notify")
    if not exe or os.environ.get("MATES_NO_NOTIFY") or word not in NOTIFY_PRIORITY:
        return
    title = f"{Path(root).name}: Qwen pane {n} {word}"
    body = " ".join((text or word).split())[:300]
    with contextlib.suppress(OSError):
        subprocess.Popen([exe, "-c", "mates", "-p", NOTIFY_PRIORITY[word], "-t", title, body],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)


def wait(args):
    p = cli._parser("wait", "mates wait N [--timeout S]")
    p.add_argument("n", type=int)
    p.add_argument("--timeout", type=float, default=cli.WAIT_DEFAULT_S)
    a = p.parse_args(args)
    root = cli._lead_root()
    # One wait per pane (Wai, 2026-11-18: leads opened a bunch of shells, two waits on one
    # pane in the same minute). A second one steps aside at once with exit 0, so no rerun loop
    # spins on it; the lock goes with this process.
    lock = cli.wait_lock_path(root, a.n)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock_f = open(lock, "w")  # noqa: SIM115 (held for the life of this wait)
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"already-waiting: another mates wait {a.n} is running on this pane; use its result")
        return 0
    state = cli._load(root)
    q = cli._qentry(state, a.n)
    task = q.get("task")
    # No task: a chat (answer sent no brief). Count from the last chat paste, else from now.
    since = q.get("chat_ts") or time.time()
    if task:
        since = task.get("paste_ts") or task["attempt_ts"]
    db = cli._db(root)
    deadline = time.time() + a.timeout
    stopped = 0
    while True:
        hit = session.find_pane(root, a.n)
        if hit is None:  # mark it closed in the state as it is now (wait may have run for a while)
            session.update(root, lambda st: session.mark_closed(st, a.n))
            print("dead")
            cli._notify(root, a.n, "dead", "the Qwen pane is gone")
            return 0
        if hit[1] == "failed":
            print("failed")
            cli._notify(root, a.n, "failed", "the Qwen pane failed to start")
            return 0
        sid = task.get("opencode_session") if task else session.opencode_session(q["worktree"], db)
        if task and sid is None:  # the row appears only with the first message (Task 0)
            new = session.opencode_session(q["worktree"], db)
            if new and new != q.get("opencode_session"):
                sid = task["opencode_session"] = q["opencode_session"] = new
                cli._patch_task(root, a.n, task["id"], opencode_session=new)
        # The one busy rule; a stop counts only when it holds on two polls in a row: one
        # capture can miss the spinner (OpenCode mid-redraw) while the database is quiet for
        # minutes between steps on the shared slot.
        # A protocol file counts once OpenCode is not replying right now (check's busy rule):
        # Qwen writes done.md and then keeps replying for a while, and check refuses meanwhile.
        # Without one, idle means no reply is running since the paste.
        found = [(word, name, *f) for name, word in (("question.md", "question"), ("done.md", "done"))
                 if (f := cli._unsafe(cli.read_protocol_file, q["worktree"], name)) is not None]
        lines = cli._screen(hit[0])
        cli.ensure_panel(hit[0], lines)  # Wai: OpenCode's side panel stays open
        still = cli.busy(q, db, hit[0], lines=lines) if found else cli.busy(q, db, hit[0], since, sid, lines=lines)
        # Still replying after it, and only OpenCode spoke since (docs/bugs.md, 2026-11-16: after
        # an automatic compaction it continues Qwen itself, and one ran on for three hours with
        # its done.md written): stop the reply and report the file. A lead's or Wai's message
        # since means Qwen is working on that, so wait on.
        if found and still and cli._qwen_live(hit[0]) and session.auto_continued(q["worktree"], db, found[0][3]):
            word, name, text, _ = found[0]
            ok = cli.stop_pane(q, db, hit[0])  # first: the lead may run check the moment it reads the result
            print(f"{word}: {cli.shown(text)}")
            cli._notify(root, a.n, word, cli.shown(text))
            if ok:
                print(f"mates: stopped Qwen pane {a.n}: it was replying after its {name} only because "
                      f"OpenCode continued it after compacting its context")
            else:
                print(f"mates: Qwen pane {a.n} is still running: OpenCode continued it after compacting "
                      f"its context, past its {name}, and two Escapes did not stop it")
            return 0
        if still and (age := _quiet_s(q["worktree"], db, since)) > cli.STALL_S:
            print("stalled")
            cli._notify(root, a.n, "stalled", f"busy but silent for {int(age // 60)} minutes")
            print(f"mates: Qwen pane {a.n} reads busy but OpenCode wrote nothing for {int(age // 60)} minutes; "
                  f"`mates discard {a.n} --share P` and do it yourself", file=sys.stderr)
            return 0
        stopped = 0 if still else stopped + 1
        if stopped >= 2:
            print(f"{found[0][0]}: {cli.shown(found[0][2])}" if found else "idle")
            if found:
                cli._notify(root, a.n, found[0][0], cli.shown(found[0][2]))
            return 0
        if time.time() >= deadline:
            print("timeout")
            return 1
        time.sleep(min(cli.WAIT_POLL_S, max(0.0, deadline - time.time())))


def _chat(root, n, pane, text):
    """An answer to a pane with no open task (owner decision, 2026-12-13): the text goes in plain
    (ASK_SUFFIX names question.md and tests, which a chat has none of); no task bookkeeping."""
    ts = time.time()
    cli._change(root, n, lambda e: e.update(chat_ts=ts))  # busy() and wait count from this paste
    cli.paste(pane, f"[from Claude] {text}")
    logrec.write(cli.LOG, {
        "repo": str(root), "task_id": uuid.uuid4().hex[:12], "summary": "chat answer",
        "event": "chat",
        "route": "pane", "reason": "chat with an idle pane", "pane": n, "outcome": "closed"})
    print(f"answered Qwen pane {n} (chat: no open task)")
    return 0


def answer(args):
    p = cli._parser("answer", 'mates answer N [--sendback] [--clear-box] [--despite-load] "<text>" | N --update "<text>"')
    p.add_argument("n", type=int)
    p.add_argument("--sendback", action="store_true")
    p.add_argument("--update", default=None)
    p.add_argument("--clear-box", action="store_true")
    p.add_argument("--despite-load", action="store_true",
                   help="answer although the machine lacks room for Qwen (logged)")
    p.add_argument("text", nargs="*")
    a = p.parse_intermixed_args(args)  # the text may come before or after the options
    if a.update is not None:
        if a.text or a.sendback:
            cli.die("--update takes its own text and is not a sendback: mates answer N --update \"<text>\"")
        text = a.update
    elif not a.text:
        cli.die('mates answer N [--sendback] "<text>"')
    else:
        text = " ".join(a.text)
    root = cli._lead_root()
    state = cli._load(root)
    q = cli._qentry(state, a.n)
    task = q.get("task")
    if not task and (a.sendback or a.update is not None):
        cli.die(f"Qwen pane {a.n} has no open task, so --sendback and --update have nothing "
                f"to change (a plain answer chats; mates send starts a task)")
    cli._load_guard(root, a.despite_load, "answer")  # an answer sets Qwen generating again
    if a.sendback and task.get("attempts", 0) >= cli.MAX_ATTEMPTS:
        # lead.md: "A second failed attempt ... mates discard N and do the task yourself". The log
        # store got a third one anyway (the retro for 11-18; Wai said yes to refusing it).
        cli.die(f"attempt {task['attempts']} on this task failed: no attempt {task['attempts'] + 1} (lead.md: a second "
                f"failed attempt means discard and do it yourself). mates discard {a.n} --share P (or --fixed "
                f"--share P if you finish Qwen's diff), then do the task yourself")
    pane = cli._live_pane(root, state, q)
    _stamp_idle(root, a.n)
    db = cli._db(root)
    if cli.busy(q, db, pane):
        cli.die(f"Qwen pane {a.n} is busy (OpenCode is replying); wait for it")
    cli._refuse_narrow(a.n, pane)
    cli._box_guard(a.n, pane, a.clear_box)
    if not task:
        return _chat(root, a.n, pane, text)
    question = cli._unsafe(cli.read_protocol, q["worktree"], "question.md")
    cli._unsafe(cli.clear_protocol, q["worktree"])
    now = time.time()
    if a.sendback:
        cli.log_attempt(root, q, "sent-back")

    def apply(e):  # only this task's fields: the same change on the saved entry and on ours
        t = e["task"]
        if a.update is not None:
            t.setdefault("updates", []).append(text)
        elif question is not None or not a.sendback:
            t["questions"].append({"q": question, "a": text})
        if a.sendback:
            t["attempts"] += 1
            t["attempt_ts"] = now
            cli._clear_review(t)
            e["lead_since"] = now
            t.pop("restarted_at", None)  # the brief went again in full: no more reminders
        t["paste_ts"] = now
    apply(q)
    cli._change(root, a.n, apply, task_id=task["id"])
    cli.paste(pane, cli._message(text, q["worktree"]))
    kind = "sendback" if a.sendback else "answer"
    _log_sent(root, a.n, task, kind, text)
    print(f"answered Qwen pane {a.n}" + (f" (sent back: attempt {task['attempts']})" if a.sendback else ""))
    if a.sendback:
        cli._remind(a.n, task)
    elif task.get("restarted_at"):
        print(f"mates: Qwen pane {a.n} was restarted during this task, so its chat may have lost the brief; lead.md "
              f"asks for mates answer {a.n} --sendback with the goal, files and check restated whole", file=sys.stderr)
    return 0
