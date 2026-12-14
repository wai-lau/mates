"""mates: Claude Code (the lead) on the left, sandboxed Qwen panes on the right.

`bin/mates` picks the tmux window and runs `cli.py launch` in the lead's pane:
that starts the Qwen panes, saves the state and prints the lead's `claude` argv
NUL-separated, which `bin/mates` runs as its child. The other subcommands are
the lead's tools and refuse unless MATES_LEAD=1 or the caller is a Claude Code session
(CLAUDECODE=1), except launch, list, log, retro and followers. `mates start` makes a Claude session that was
started as plain `claude` the lead. The commands live in delegate, review, landing,
launch, restarts, reaper, screen, tasklog and panes; cli re-exports their names (cli.<name>).
"""
import argparse
import contextlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

if __name__ == "__main__":  # panes.py imports cli: let it get this module, not a second copy
    sys.modules.setdefault("cli", sys.modules[__name__])

import delegate
import feedback
import gitsafe
import layout
import loadguard
import landing
import logrec
import launch
import panectl
import panes
import leadrequests
import reaper
import restarts
import review
import screen
import session
import tasklog
from gitsafe import GitError, git_safe

IDLE_CLOSE_S = 600  # owner rule, 2026-11-27: close them more aggressively to save resources (was 30 min)
REAP_POLL_S = 300

# {worktree}: the pane's worktree, the same path inside the sandbox. OpenCode's write tool takes an absolute
# path, and Qwen once turned `.mates/question.md` into /mates/question.md, which mates never sees (spire 11-12).
ASK_SUFFIX = ("(If any name, file or expected result above is not stated exactly, write your question "
              "to {worktree}/.mates/question.md and stop before editing. Do not edit tests unless told. " + panes.NO_CREDIT + ")")
HERE = Path(__file__).resolve().parent
LEAD_PROMPT = (HERE / "lead.md", HERE / "lead-lessons.md")
QWEN_LIVE = "@mates-qwen-live"  # set on a Qwen pane while its qwen runs (qwen_cmd)
OPEN_COMMANDS = {"launch", "list", "log", "retro", "followers"}  # the rest run only from a lead (see _is_lead)


def die(msg, code=2):
    feedback.refusal(msg, OPEN_COMMANDS)
    print(f"mates: {msg}", file=sys.stderr)
    raise SystemExit(code)


def _log_despite_load(root, reason, command):
    """Log, as a pane event (route "pane"), that the lead overrode the CPU-load guard."""
    logrec.write(LOG, {"repo": str(root), "task_id": uuid.uuid4().hex[:12],
                       "summary": f"despite-load {command}", "event": "despite-load", "route": "pane",
                       "reason": reason, "outcome": "closed"})


def _load_guard(root, despite, command):
    """Refuse to start Qwen generating while the machine lacks room for it (owner rule, 2026-12-13:
    the bar is on the resources Qwen uses; see loadguard). `--despite-load` goes
    ahead, says so and logs it."""
    reason = loadguard.load_refusal()
    if reason is None:
        return
    if loadguard.qwen_always(root):  # this repo runs Qwen whenever it needs (owner, 2026-12-13)
        print(f"mates: {reason}; going ahead (this repo runs Qwen whenever it needs)",
              file=sys.stderr)
        _log_despite_load(root, reason, command)
        return
    if despite:
        print(f"mates: {reason}; going ahead (--despite-load)", file=sys.stderr)
        _log_despite_load(root, reason, command)
        return
    die(f"{reason}: Qwen is skipped while the machine lacks room for it. Route this task to a "
        "Claude follower or do it "
        f"yourself (mates {command} --despite-load overrides)")


def _qwen_work_open(skip=None):
    """True while any open Qwen pane, in any repo, holds a task: `skip` is (root, n) of the pane that
    is ending its own. One Ollama serves every repo's panes, so the others count too."""
    for path in sorted(session.STATE_DIR.glob("*.json")):
        try:
            st = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for q in st.get("qwens", []) if isinstance(st, dict) else []:
            if q.get("closed") or not q.get("task") or (str(st.get("root")), q.get("n")) == skip:
                continue
            return True
    return False


def unload_if_idle(root, n):
    """When Qwen pane n's work ends and no other pane has a task, unload the model from Ollama
    (else it stays loaded for OLLAMA_KEEP_ALIVE, 60 minutes). Best effort; one line says what happened."""
    try:
        if _qwen_work_open(skip=(str(root), n)):
            return
        print(f"mates: {loadguard.unload_model()}")
    except Exception as e:  # never fail the command that ended the work
        print(f"mates: could not unload the Qwen model ({e})", file=sys.stderr)


def _claude():
    return os.environ.get("MATES_CLAUDE") or "claude"


def _entry(root, n):
    return {"n": n, "worktree": str(Path(root) / ".claude" / "worktrees" / f"mates-qwen-{n}"),
            "branch": f"mates/qwen-{n}", "opencode_session": None, "closed": False, "task": None,
            "idle_since": None}


# --- shared helpers ---------------------------------------------------------------------

def save_state(root, state):
    """Refresh state["widths"] while the mates window is live, then save."""
    lead = session.find_lead(root)
    if lead is not None:
        panes = {lead: "lead"}
        for q in state.get("qwens", []):
            hit = None if q.get("closed") else session.find_pane(root, q["n"])
            if hit:
                panes[hit[0]] = q["n"]
        with contextlib.suppress(RuntimeError):  # widths are cosmetic: keep the saved ones
            state["widths"] = layout.pane_widths(panes)
    session.save(root, state)


def snapshot(root, n, base):
    """The tree of Qwen worktree n as it is now: a temp index seeded with `base`, then
    every change outside `.mates/` added (untracked files too). Tracked `.mates/*`
    keep their `base` version; Qwen's edits there and untracked `.mates/*` never
    reach the tree. New objects go to a private quarantine store and reach the shared
    one (which Qwen panes can read) only after `_verify_snapshot` passes."""
    with tempfile.TemporaryDirectory(prefix="mates-snap-") as tmp:
        idx = Path(tmp) / "index"
        objs = Path(tmp) / "objects"
        objs.mkdir()
        q = {"index": idx, "attrs": base, "objects": objs}
        git_safe(root, n, "read-tree", base, **q)
        # Not `add -A -- . ':!.mates'`: git exits 1 when an excluded path is also ignored
        # (info/exclude lists .mates/). Add everything, then put .mates back as it was at base.
        git_safe(root, n, "add", "-A", "--", ".", **q)
        git_safe(root, n, "rm", "-r", "-f", "-q", "--cached", "--ignore-unmatch", "--", ".mates", **q)
        kept = git_safe(root, n, "ls-tree", "-r", "-z", "--full-tree", base, "--", ".mates", **q).stdout
        if kept:
            git_safe(root, n, "update-index", "-z", "--index-info", input=kept, **q)
        tree = git_safe(root, n, "write-tree", **q).stdout.strip()
        _verify_snapshot(root, n, base, tree, objs)
        gitsafe.promote(root, objs)
    return tree


def _read_nofollow(top, rel):
    """(mode, bytes) of worktree path `rel` with no link followed on the way: "120000" and
    the link text for a link, "file" and the content for a regular file. OSError otherwise."""
    *dirs, last = rel.split("/")
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for d in dirs:
            nfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        st = os.stat(last, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            return "120000", os.fsencode(os.readlink(last, dir_fd=fd))
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{rel} is not a regular file")
        ffd = os.open(last, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(ffd, "rb") as f:
            return "file", f.read()
    finally:
        os.close(fd)


def _verify_snapshot(root, n, base, tree, objects=None):
    """Refuse a snapshot that differs from the worktree read again with no link followed.
    `git add` runs as the owner while sandbox processes may still run: one that swaps a file
    for a link to an owner file while git reads it would put that file in the snapshot, then
    the diff, then main (security audit, 2026-11-13). Qwen can't read owner files, so it can't
    make the re-read match."""
    _, _, wt = gitsafe.dirs(root, n)
    out = git_safe(root, n, "diff-tree", "-r", "-z", "--no-renames", base, tree, attrs=base,
                   objects=objects).stdout
    fields = out.split("\0")
    for meta, path in zip(fields[0::2], fields[1::2], strict=False):
        if not meta.startswith(":"):
            continue
        _, mode, _, sha, status = meta[1:].split(" ")
        if status.startswith("D") or mode == "160000":
            continue
        try:
            kind, data = _read_nofollow(str(wt), path)
        except OSError as e:
            raise GitError(f"{path} changed while mates read it ({e}); not taking this snapshot") from e
        if (kind == "120000") != (mode == "120000"):
            raise GitError(f"{path} changed while mates read it (file and link swapped); not taking this snapshot")
        args = ("hash-object", "--no-filters", "--stdin") if kind == "120000" else ("hash-object", "--path", path, "--stdin")
        if git_safe(root, n, *args, input=data, attrs=base).stdout.decode().strip() != sha:
            raise GitError(f"{path} changed while mates read it; not taking this snapshot")


def worktree_dirty(root, n, base="HEAD"):
    """Paths where Qwen worktree n differs from `base` (its HEAD, or a task's include base;
    untracked included, `.mates/` left out); empty means clean."""
    head = git_safe(root, n, "rev-parse", f"{base}^{{tree}}").stdout.strip()
    tree = snapshot(root, n, base)  # HEAD is a commit mates put there
    if tree == head:
        return []
    out = git_safe(root, n, "diff", "--name-only", "-z", "--no-renames", head, tree, attrs=base)
    return [p for p in out.stdout.split("\0") if p]


# --- delegation: helpers ---------------------------------------------------------------

LOG = Path.home() / ".claude" / "mates" / "log.jsonl"
TEXT_MAX = 2000  # Qwen's done/question text is cut here
WAIT_DEFAULT_S = 1800
WAIT_POLL_S = 2.0
STALL_S = 1800  # a pane that reads busy while OpenCode has written nothing for this long is stalled
SESSION_WAIT_S = 30  # send: how long to look for the OpenCode session row after the message
SESSION_POLL_S = 0.5
CHECK_TAIL = 20
CHECK_TIMEOUT_S = 1800  # a check still running after this is killed and fails ("timed out")
_CONTROL, _FORGED = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]"), re.compile(r"^(?=mates:)", re.M)


def shown(text):
    """Qwen's text, safe for the lead: control characters become "?" (nothing rewrites the
    terminal) and a line starting "mates:" gets "| " (none reads as mates' own)."""
    return _FORGED.sub("| ", _CONTROL.sub("?", text))


PROTOCOL = ("done.md", "question.md")


class Unsafe(Exception):
    """Qwen's .mates folder or a protocol file is not what it should be (a link, a fifo)."""


def _lead_root():
    root = os.environ.get("MATES_ROOT") or _root()
    return str(Path(root).resolve())


def _int(s, what="N"):
    try:
        return int(s)
    except ValueError:
        die(f"{what} must be a pane number, not {s!r}")


def _load(root):
    state = session.load(root)
    if state is None:
        die("no mates state for this repo (run mates start from this Claude session, or start it with mates)")
    return state


def _qentry(state, n):
    for q in state["qwens"]:
        if q["n"] == n:
            return q
    die(f"there is no Qwen pane {n}")


def _tmux_out(*args):
    r = subprocess.run([layout.TMUX, *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"tmux {args[0]} failed: {r.stderr.strip()}")
    return r.stdout


def _change(root, n, fn, task_id=None):
    """Change entry n, and only it, under the state lock on the saved state as it is now.
    A command that works for minutes holds an old copy of the state: writing that copy back
    undid what other commands did meanwhile (2026-11-17 reviews), so a command writes only
    the fields it owns through here. With `task_id`, fn runs only while the entry's task is
    still that one."""
    def apply(st):
        e = next((x for x in st.get("qwens", []) if x["n"] == n), None)
        if e is None or (task_id is not None and (e.get("task") or {}).get("id") != task_id):
            return
        fn(e)
    session.update(root, apply)


def _find(root, state, q):
    """(pane_id, status) for entry q; a pane Wai closed is marked closed, in `state` and
    in the saved entry only (session.mark_closed: never while the lead pane is gone too)."""
    hit = session.find_pane(root, q["n"])
    if hit is None and session.mark_closed(state, q["n"]):
        session.update(root, lambda st: session.mark_closed(st, q["n"]))
    return hit


def _live_pane(root, state, q):
    """The pane id of entry q, refusing unless OpenCode runs in it now."""
    if q.get("closed"):
        if q.get("closed_idle"):
            die(f"Qwen pane {q['n']} was closed after {IDLE_CLOSE_S // 60} minutes unused (mates add opens it again)")
        if q.get("closed_load"):
            die(f"Qwen pane {q['n']} was not started: no room for Qwen at launch "
                "(mates add opens it)")
        die(f"Qwen pane {q['n']} is closed (mates add opens one)")
    hit = _find(root, state, q)
    if hit is None:
        die(f"Qwen pane {q['n']} is gone" + ("; marked it closed (mates add opens one)" if q.get("closed") else ""))
    pane, status = hit
    if status == "failed":
        die(f"Qwen pane {q['n']} ({pane}) failed: qwen exited with an error; read the pane, then restart it")
    if _tmux_out("display", "-p", "-t", pane, "#{" + QWEN_LIVE + "}").strip() != "1":
        die(f"Qwen pane {q['n']} ({pane}) is not running qwen (no {QWEN_LIVE})")
    return pane


def _db(root):
    try:
        return session.opencode_db(root)
    except (OSError, subprocess.CalledProcessError) as e:
        die(f"cannot find the OpenCode sessions: {getattr(e, 'stderr', None) or e}")


PASTE_GRACE_S = 30  # after mates' own paste, the spinner takes a moment: the database counts
# A reply mid-step with no write for this long no longer reads busy without the spinner. A
# request can wait for the one shared model slot up to OpenCode's headerTimeout (3600 s in
# bin/qwen) writing nothing (2026-11-17: 30 min of queueing read as idle), so this is past it.
MID_REPLY_S = 3900
PANE_STAGGER_S = 5  # a launch starts a repo's panes this far apart (OpenCode's database race)
QWEN_TASK_CAP = 3  # at most this many open Qwen tasks machine-wide


def _open_qwen_tasks():
    """`<repo folder>:<n>` of every open lead task (not direct, pane not closed) in every
    repo's saved state."""
    out = []
    for f in sorted(Path(session.STATE_DIR).glob("*.json")):
        try:
            st = json.loads(f.read_text())
            name = Path(st["root"]).name
            out += [f"{name}:{q['n']}" for q in st.get("qwens") or []
                    if q.get("task") and not q["task"].get("direct") and not q.get("closed")]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def _parser(name, usage):
    return argparse.ArgumentParser(prog=f"mates {name}", usage=usage)


# Moved to launch.py; kept reachable as cli.<name> (tests and other modules use them).
SANDBOX_VARS = launch.SANDBOX_VARS
brief_dir = launch.brief_dir
_write_brief = launch._write_brief
_clear_brief = launch._clear_brief
sandbox_env = launch.sandbox_env
qwen_cmd = launch.qwen_cmd
release_pane = launch.release_pane
_lead_prompt = launch._lead_prompt
_claude_plan = launch._claude_plan
_qwen_entries = launch._qwen_entries
launch_plan = launch.launch_plan
_pane_theme = launch._pane_theme
_claude_argv = launch._claude_argv
_root = launch._root
_warm = launch._warm
_runtime = launch._runtime
_parse_launch = launch._parse_launch
_even_stack = launch._even_stack
_split_qwens = launch._split_qwens
_is_lead = launch._is_lead
_claude_pid = launch._claude_pid
followers = launch.followers
start = launch.start
_drop_open_tasks = launch._drop_open_tasks
launch = launch.launch

# Moved to tasklog.py; kept reachable as cli.<name> (tests and other modules use them).
_message = tasklog._message
_mates_fd = tasklog._mates_fd
read_protocol = tasklog.read_protocol
read_protocol_file = tasklog.read_protocol_file
clear_protocol = tasklog.clear_protocol
_unsafe = tasklog._unsafe
_lead_head = tasklog._lead_head
_keep = tasklog._keep
_snapshot_commit = tasklog._snapshot_commit
_reset_worktree = tasklog._reset_worktree
_task = tasklog._task
_clear_review = tasklog._clear_review
answered_by = tasklog.answered_by
_costs = tasklog._costs
log_attempt, own_flags = tasklog.log_attempt, tasklog.own_flags
MAX_ATTEMPTS = tasklog.MAX_ATTEMPTS
_remind = tasklog._remind
git_lead = gitsafe.git_lead

merge, sync, discard, keep_work, stop_pane, commit_subject = (
    landing.merge, landing.sync, landing.discard, landing.keep_work,
    landing.stop_pane, landing.commit_subject)
_qwen_live, STOP_ARM_S, STOP_S = landing._qwen_live, landing.STOP_ARM_S, landing.STOP_S  # tests patch the times
_rmtree, _unpacked, _check_args, _sweep_checks, run_check, check = (review._rmtree, review._unpacked,
        review._check_args, review._sweep_checks, review.run_check, review.check)
_diff_parts, _binary_paths, _snapshot_diff, diff = (review._diff_parts, review._binary_paths,
        review._snapshot_diff, review.diff)
DIFF_PART_CHARS = review.DIFF_PART_CHARS

# Moved to screen.py; kept reachable as cli.<name> (tests patch busy and input_empty here).
INPUT_EMPTY = screen.INPUT_EMPTY
ESCAPE_INTERRUPT = screen.ESCAPE_INTERRUPT
SPIN_GLYPHS = screen.SPIN_GLYPHS
ESCAPE_AGAIN = screen.ESCAPE_AGAIN
_box_border = screen._box_border
_footer = screen._footer
_PANELS_CLOSED = screen._PANELS_CLOSED
_panel_hidden = screen._panel_hidden
ensure_panel = screen.ensure_panel
_spinner = screen._spinner
_screen = screen._screen
screen_busy = screen.screen_busy
_pane_started = screen._pane_started
busy = screen.busy
input_text = screen.input_text
input_empty = screen.input_empty
PANEL_REDRAW_S = screen.PANEL_REDRAW_S
BOX_TEXT_SHOWN = screen.BOX_TEXT_SHOWN
BSPACE_MARGIN = screen.BSPACE_MARGIN
BSPACE_CHUNK = screen.BSPACE_CHUNK
CHAT_MIN = screen.CHAT_MIN
_chat_squeezed = screen._chat_squeezed
_focus_lead = screen._focus_lead
_reopening_panels = screen._reopening_panels
_box_guard = screen._box_guard
paste = screen.paste

COMMANDS = {"launch": launch, "retro": restarts.retro, "send": _reopening_panels(delegate.send), "wait": delegate.wait,
            "answer": _reopening_panels(delegate.answer), "requests": leadrequests.requests_cmd, "check": check,
            "diff": diff, "merge": merge, "sync": sync, "discard": discard, "add": panes.add,
            "remove": panes.remove, "list": panes.list_, "log": panes.log,
            "log-route": panes.log_route, "runtime": restarts.runtime_cmd, "restart": restarts.restart_cmd,
            "parallel": restarts.parallel_cmd, "reap": reaper.reap, "start": start,
            "followers": followers, "interrupt": panectl.interrupt,
            "new": _reopening_panels(panectl.new), "feedback": feedback.feedback_cmd}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        die("usage: cli.py <command> ...")
    cmd, args = feedback.current(argv[0]), argv[1:]
    if cmd not in OPEN_COMMANDS and not _is_lead():
        die(f"`mates {cmd}` runs only from a Claude session (CLAUDECODE=1) or the mates lead (MATES_LEAD=1)")
    if cmd not in COMMANDS:
        die(f"unknown command {cmd!r}")
    try:
        rc = COMMANDS[cmd](args)
        leadrequests.remind(cmd not in OPEN_COMMANDS and cmd != "requests")
        return rc
    except GitError as e:  # exit 3: 1 means wait's timeout, which a lead's loop reruns
        die(f"git failed: {e}", 3)
    except RuntimeError as e:  # tmux failures (paste, display, capture-pane)
        die(str(e), 3)
    except sqlite3.Error as e:  # a safety net: Qwen controls OpenCode's database; readers handle it themselves
        die(f"cannot read OpenCode's database: {e}", 3)


# Moved to restarts.py, reaper.py, landing.py, review.py, and delegate.py; kept reachable as cli.<name> (tests patch some here).
restart_cmd, runtime_cmd, parallel_cmd, retro = restarts.restart_cmd, restarts.runtime_cmd, restarts.parallel_cmd, restarts.retro
_refuse_narrow = restarts._refuse_narrow  # send and answer use it
reap, start_reaper, reaper_lock = reaper.reap, reaper.start_reaper, reaper.reaper_lock
_newest_message_time = reaper._newest_message_time  # a test reads it
send = _reopening_panels(delegate.send)
wait = delegate.wait
answer = _reopening_panels(delegate.answer)
cap_lock_path, sent_path, wait_lock_path, _notify, _stamp_idle, _send_guards, _cap_message = (
    delegate.cap_lock_path, delegate.sent_path, delegate.wait_lock_path, delegate._notify,
    delegate._stamp_idle, delegate._send_guards, delegate._cap_message)
_log_started, _log_sent, _reserve_task, _patch_task, _quiet_s = (
    delegate._log_started, delegate._log_sent, delegate._reserve_task, delegate._patch_task, delegate._quiet_s)
NOTIFY_PRIORITY = delegate.NOTIFY_PRIORITY

if __name__ == "__main__":
    sys.exit(main())
