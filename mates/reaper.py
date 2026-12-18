"""Idle pane reaper: close panes that sit idle, and log the close as a pane event."""
import fcntl
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import cli
import layout
import logrec
import session


REFIT_POLL_S = 10  # how often the watcher looks for a squeezed display card (loadguard.refit_if_squeezed)


def _newest_message_time(q, db):
    """Epoch seconds of the newest OpenCode reply in entry q's worktree, 0 with none, or
    None when the database can't be read (the reaper then leaves the pane alone)."""
    try:
        _, _, last_reply = session.opencode_usage(q["worktree"], db, 0)
    except (OSError, cli.sqlite3.Error) as e:
        print(f"mates reap: cannot read Qwen pane {q['n']}'s sessions: {e}", file=sys.stderr)
        return None
    return last_reply or 0


def reap(args):
    """Close Qwen panes unused for cli.IDLE_CLOSE_S seconds."""
    p = cli._parser("reap", "mates reap [--watch]")
    p.add_argument("--watch", action="store_true")
    a = p.parse_args(args)

    if a.watch:
        root = cli._lead_root()
        lock = reaper_lock(root)
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "a") as f, open(refit_lock(), "a") as card:
            try:  # one watcher per repo: a relaunch finds the first one running and leaves
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0
            short = {}  # unload_if_windows_short's memory, kept for this watcher's life
            while session.find_lead(root):
                cli.reap([])  # through cli, so a patched cli.reap is what runs
                end = time.time() + cli.REAP_POLL_S
                while time.time() < end:  # the refit needs a gap between requests: look often
                    if _holds(card) and (note := cli.loadguard.refit_if_squeezed()):
                        print(f"mates: {note}", file=sys.stderr)
                    if _holds(card) and (note := cli.loadguard.unload_if_windows_short(short)):
                        print(f"mates: {note}", file=sys.stderr)
                        _log_windows_unload(root, note)
                    time.sleep(min(REFIT_POLL_S, max(0.0, end - time.time())))
        return 0

    root = cli._lead_root()
    state = cli._load(root)
    db = cli._db(root)
    now = time.time()

    def change(n, fn):
        """Change entry n under the state lock, only while it still has no task and is
        open: reap looks for seconds, and a send may attach a task meanwhile. Writing
        reap's own copy of the state back would drop that task."""
        def apply(st):
            e = next((x for x in st.get("qwens", []) if x["n"] == n), None)
            if e is not None and not e.get("task") and not e.get("closed"):
                fn(e)
        session.update(root, apply)

    for q in state["qwens"]:
        if q.get("closed") or q.get("task"):
            continue
        n, hit = q["n"], session.find_pane(root, q["n"])  # not _find: that saves; change() writes the one entry
        if hit is None:
            change(n, lambda e: e.update(closed=True))
            continue
        if q.get("idle_since") is None:  # the first look at this entry starts its clock
            change(n, lambda e: e.update(idle_since=e.get("idle_since") or now))
            continue
        newest = _newest_message_time(q, db)
        if newest is None or now - max(q["idle_since"], newest) < cli.IDLE_CLOSE_S:
            continue
        try:
            if cli.busy(q, db, hit[0]) or not cli.input_empty(hit[0]):
                continue
        except (RuntimeError, OSError, cli.sqlite3.Error) as e:
            print(f"mates reap: left Qwen pane {n} open: {e}", file=sys.stderr)
            continue
        closed = []

        def close(e, pane=hit[0], closed=closed, newest=newest):
            # On the entry as it is now: a send or answer that stamped idle_since while reap looked
            # means the pane is in use (it closed a pane during send's base check, 2026-11-17).
            if time.time() - max(e.get("idle_since") or 0, newest) < cli.IDLE_CLOSE_S:
                return
            r = subprocess.run([layout.TMUX, "kill-pane", "-t", pane], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"mates reap: cannot close {pane}: {r.stderr.strip()}", file=sys.stderr)
                return
            e.update(closed=True, closed_idle=True, idle_since=now,
                     chat_unclosed=e.get("chat_count") or 0)
            closed.append(dict(e))
        change(n, close)
        for e in closed:
            _log_idle_close(root, e)
            print(f"closed idle Qwen pane {n} ({hit[0]})")
            cli.unload_if_idle(root, n)
    return 0


def _log_windows_unload(root, note):
    logrec.write(cli.LOG, {"repo": str(root), "task_id": uuid.uuid4().hex[:12],
                           "summary": "unloaded the model: Windows short of memory",
                           "event": "windows-unload", "route": "pane", "reason": note,
                           "outcome": "closed", "pane": None})


def _log_idle_close(root, q):
    """Log an idle close as a pane event (route "pane"), never as a Qwen task. A chat still open on
    the pane is named in the row, and chat.unclosed_notice asks the lead for its result."""
    n_chat = q.get("chat_unclosed")
    chat = {"chat_messages": n_chat} if n_chat else {}
    logrec.write(cli.LOG, {"repo": str(root), "task_id": uuid.uuid4().hex[:12],
                           "summary": f"idle-close qwen-{q['n']}", "event": "idle-close", "n": q["n"],
                           "route": "pane", "reason": f"unused for {cli.IDLE_CLOSE_S // 60} minutes"
                           + ("; its chat has no result logged" if n_chat else ""),
                           "outcome": "closed", "pane": q["n"], **chat})


def reaper_lock(root):
    """The lock that keeps one `mates reap --watch` per repo."""
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / "mates" / f"reap-{session.repo_key(str(root))}.lock"


def refit_lock():
    """The lock of the one watcher on this machine that looks at the display card."""
    return reaper_lock("/").with_name("refit.lock")


def _holds(f):
    """True when this process has, or now gets, the lock on `f`; it keeps it until it ends."""
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def start_reaper(root):
    """Start `mates reap --watch` for this repo, detached: it ends with the lead pane."""
    subprocess.Popen([sys.executable, str(cli.HERE / "cli.py"), "reap", "--watch"],
                     env={**os.environ, "MATES_LEAD": "1", "MATES_ROOT": str(root)},
                     cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
