"""Idle pane reaper: close panes that sit idle, and log the close as a pane event."""
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import autoclose
import cli
import layout
import logrec
import session
import shrink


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


def _sessions_db(root):
    """OpenCode's database for `root`, or None, with one line saying why the repo is passed over:
    its folder is gone, or the sandbox refuses to mount it (the home folder, a secret path). It
    ends no command: a refusal here used to end the whole watcher (the retro for 2026-12-23)."""
    try:
        return session.opencode_db(root)
    except (OSError, subprocess.CalledProcessError) as e:
        why = "the folder no longer exists" if not os.path.isdir(root) else \
            " ".join(str(getattr(e, "stderr", None) or e).split())
    print(f"mates reap: passed over {root}: {why}", file=sys.stderr)
    return None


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
            idle = {}  # shrink.tick's memory
            unused = {}  # autoclose.tick's memory
            short = {}  # unload_if_windows_short's memory, kept for this watcher's life
            code = code_stamp()
            while session.find_lead(root):
                code = restart_on_new_code(code)
                cli.reap([])  # through cli, so a patched cli.reap is what runs
                end = time.time() + cli.REAP_POLL_S
                while time.time() < end:  # the refit needs a gap between requests: look often
                    if _holds(card) and (note := cli.loadguard.refit_if_squeezed()):
                        _log_unload(root, "refit", "the display card is full", note)
                    if _holds(card) and (note := cli.loadguard.unload_if_windows_short(short)):
                        cli.loadguard.note_unload()
                        _log_unload(root, "windows-unload", "Windows short of memory", note)
                    if _holds(card) and (names := shrink.tick(idle, time.time())):
                        print(f"mates: shortened idle chats: {', '.join(names)}", file=sys.stderr)
                    if _holds(card):
                        autoclose.tick(unused, time.time())
                    time.sleep(min(REFIT_POLL_S, max(0.0, end - time.time())))
        return 0

    root = cli._lead_root()
    state = cli._load(root)
    db = None  # looked up at the first open pane: a repo with none needs no database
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
        db = db or _sessions_db(root)
        if db is None:
            return 0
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


def _panes_in_use():
    """Qwen panes, in any repo, that hold a task or had a chat message in the last hour:
    [(repo, pane number)], the most recently used first. The unload is a machine event; these
    are the panes it affects. The hand-launched Qwen's entry is a worktree, not a pane."""
    used, now = [], time.time()
    for path in sorted(session.STATE_DIR.glob("*.json")):
        try:
            st = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for q in st.get("qwens", []) if isinstance(st, dict) else []:
            if q.get("closed") or q.get("hand"):
                continue
            last = max((q.get("task") or {}).get("paste_ts") or 0, q.get("chat_ts") or 0)
            if q.get("task") or now - (q.get("chat_ts") or 0) < 3600:
                used.append((last, str(st.get("root")), q.get("n")))
    return [(r, n) for _, r, n in sorted(used, key=lambda u: -u[0])]


def _log_unload(root, event, why, note):
    """One row per unload the watcher made (what it prints goes nowhere), under the repo whose
    pane was in use (the watcher's own when none was). It happens only between replies, so no
    reply is cut off."""
    used = _panes_in_use()
    logrec.write(cli.LOG, {"repo": used[0][0] if used else str(root),
                           "task_id": uuid.uuid4().hex[:12],
                           "summary": f"unloaded the model: {why}",
                           "event": event, "route": "pane", "reason": note,
                           "outcome": "closed", "pane": used[0][1] if len(used) == 1 else None,
                           "panes_in_use": [f"{os.path.basename(r)}:{n}" for r, n in used],
                           "cut_off": False})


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
    """The lock of the one watcher on this machine that looks at the display card and at the idle
    chats (shrink.py)."""
    return reaper_lock("/").with_name("refit.lock")


def _holds(f):
    """True when this process has, or now gets, the lock on `f`; it keeps it until it ends."""
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


CODE_SETTLE_S = 30  # a change this recent may be half written (a checkout, an edit): wait
# The new code must import and still have the entry points a watcher runs (cli.main, reaper.reap).
IMPORT_CHECK = ("import cli, reaper; "
                "assert callable(getattr(cli, 'main', None)) "
                "and callable(getattr(reaper, 'reap', None))")


def code_stamp(here=None):
    """The newest modification time of mates' own Python files (one unlinked between the glob
    and its stat is skipped: a checkout replaces files)."""
    times = []
    for p in Path(here or cli.HERE).glob("*.py"):
        with contextlib.suppress(OSError):
            times.append(p.stat().st_mtime)
    return max(times, default=0.0)


def restart_on_new_code(seen, here=None, now=None, execv=os.execv):
    """A watcher runs for days and keeps the code it started with (a fix that never reached the
    running watchers had to be restarted by hand, 2026-12-18). When mates' files have changed
    and settled, and the new code imports, replace this process with one on it: the same argv
    and environment; the locks it held are released and taken again by the new process.
    Returns the stamp to keep looking from."""
    here = Path(here or cli.HERE)
    if Path(sys.argv[0]).name != "cli.py":  # run in-process (tests): nothing to replace
        return seen
    try:
        stamp = code_stamp(here)
        if stamp == seen or (now or time.time()) - stamp < CODE_SETTLE_S:
            return seen
        if empty := sorted(p.name for p in here.glob("*.py") if p.stat().st_size == 0):
            # a crash can leave a file 0 bytes, and an empty cli.py imports fine
            print(f"mates reap: mates' code changed but {', '.join(empty)} is empty; "
                  "keeping the old",
                  file=sys.stderr)
            return stamp
        ok = subprocess.run([sys.executable, "-c", IMPORT_CHECK], cwd=here,
                            capture_output=True, timeout=60).returncode == 0
        if not ok:
            print("mates reap: mates' code changed but does not import; keeping the old",
                  file=sys.stderr)
            return stamp
        execv(sys.executable, [sys.executable, *sys.argv])
    except (OSError, subprocess.SubprocessError) as e:  # the watcher lives on; next poll retries
        print(f"mates reap: cannot restart on mates' new code: {e}", file=sys.stderr)
        return seen
    return stamp


def start_reaper(root):
    """Start `mates reap --watch` for this repo, detached: it ends with the lead pane."""
    subprocess.Popen([sys.executable, str(cli.HERE / "cli.py"), "reap", "--watch"],
                     env={**os.environ, "MATES_LEAD": "1", "MATES_ROOT": str(root)},
                     cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
