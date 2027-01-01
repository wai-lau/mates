"""Restart and runtime commands: restart one idle pane, build and apply a runtime, toggle parallel."""
# Owner rules, 2026-11-11: the leader may install things so that Qwen can run (the sandboxed-install
# option), and Claude must not just install whatever Qwen tells it to. The lead commits
# .mates/runtime.sh (or a public repo's local recipe); this builds it in the build sandbox
# (runtime.py: only its lockfiles go in, only package registries come out), logs why, and restarts
# the Qwen panes on it.
import time
import uuid
from pathlib import Path

import cli
import fsutil
import guard
import layout
import logrec
import runtime
import session


def _restart_pane(root, pane, q, sid, dest):
    """Restart Qwen pane `pane` on runtime `dest`, in OpenCode session `sid` (its chat kept)."""
    cli._tmux_out("set-option", "-p", "-u", "-t", pane, cli.QWEN_LIVE)  # -k kills the wrapper before it unsets it
    cli._tmux_out("respawn-pane", "-k", "-t", pane, "-c", str(root), cli.qwen_cmd(q["worktree"], sid, dest, root))
    session.tag_pane(pane, root, q["n"])  # also clears a failed mark
    cli.release_pane(pane)


def restart_cmd(args):
    """Restart one idle Qwen pane on the current bin/qwen and relays, its chat kept: a pane runs
    the code it started with (2026-11-18: panes started before Wai's own qwen got priority on the
    model kept the old relay)."""
    p = cli._parser("restart", "mates restart N")
    p.add_argument("n", type=int)
    a = p.parse_args(args)
    root = cli._lead_root()
    state = cli._load(root)
    q = next((x for x in state["qwens"] if x["n"] == a.n and not x.get("closed")), None)
    hit = None if q is None else cli._find(root, state, q)
    if hit is None:
        cli.die(f"no open Qwen pane {a.n}")
    db = cli._db(root)
    why = _not_restartable(q, hit[0], db)
    if why:
        cli.die(f"Qwen pane {a.n} is {why}; run mates restart {a.n} again when it is idle", 3)
    sid = session.opencode_session(q["worktree"], db)
    _restart_pane(root, hit[0], q, sid, q.get("runtime") or state.get("runtime"))
    if q.get("task"):  # `mates answer` reminds the lead to resend the whole brief (the retro for 11-30)
        cli._patch_task(root, a.n, q["task"]["id"], restarted_at=time.time())
    print(f"restarted Qwen pane {a.n} ({hit[0]})" + (" with its chat" if sid else ", new chat"))
    return 0


def refuse_unmounted_proofs(root, n, pane, check):
    """A send whose check reads the proof files is refused while the pane lacks them: a pane mounts
    `.mates/proofs` only when the folder is there as it starts, so in one opened before it Qwen
    found no proof script while `mates check` ran them (the retro for 2026-12-23). tmux keeps the
    command the pane was started with."""
    if not guard.reads_proofs(check) or not (Path(root) / ".mates" / "proofs").is_dir():
        return
    try:
        started = cli._tmux_out("display", "-p", "-t", pane, "#{pane_start_command}")
    except RuntimeError:
        return  # unknown: the check itself still runs with the proof files
    if "QWEN_ROOT=" in started and "QWEN_PROOFS=" not in started:
        cli.die(f"Qwen pane {n} was opened before .mates/proofs existed, so Qwen cannot open the "
                f"proof files this check reads. Run mates restart {n} (its chat is kept), then "
                "send again")


def _log_runtime(root, base, reason, h, outcome, restarted):
    logrec.write(cli.LOG, {"repo": str(root), "task_id": uuid.uuid4().hex[:12], "route": "runtime",
                           "summary": f"runtime {h}: {', '.join(runtime.runtime_files(root, base))}",
                           "reason": reason, "outcome": outcome, "runtime": h, "restarted": restarted})


def _refuse_narrow(n, pane):
    """A pane under layout.MIN_COLS wide or layout.MIN_ROWS tall cannot draw OpenCode, so its
    input box is unreadable and the typing guard would misreport it (human-music, 2026-11-16:
    a 1-column pane)."""
    def size():
        out = cli._tmux_out("display", "-p", "-t", pane, "#{pane_width} #{pane_height}")
        return map(int, out.split())
    try:
        width, height = size()
        if width < layout.MIN_COLS and _widen(pane):  # what `mates add` does: the lead gives way
            width, height = size()
    except (RuntimeError, ValueError):
        return  # size unknown: the input-box guard still fails closed
    if width < layout.MIN_COLS:
        cli.die(f"Qwen pane {n} is {width} columns wide, too narrow for OpenCode "
                f"(needs {layout.MIN_COLS}), "
                f"and the window has no room to widen it: close another pane")
    if height < layout.MIN_ROWS:
        cli.die(f"Qwen pane {n} is {height} rows tall, too short for OpenCode (needs {layout.MIN_ROWS}); "
                f"heighten it (tmux resize-pane -t {pane} -y 20) or close another pane with `mates remove N`")


def _widen(pane):
    """Widen a narrow Qwen pane the way `mates add` does (layout.even_qwen_panes: the lead pane
    directly left of it gives up columns, never below a third of the window). True when it
    resized anything."""
    try:
        lead = session.find_lead(cli._lead_root())
        if not lead:
            return False
        resize, _ = layout.even_qwen_panes({lead: "lead", pane: "qwen"})
    except (RuntimeError, OSError, SystemExit):
        return False
    widths = [argv for argv in resize if "-x" in argv]
    for argv in widths:
        layout._tmux(*argv)
    return bool(widths)


def _not_restartable(q, pane, db):
    """Why Qwen pane q must not be restarted now, or None."""
    if cli.busy(q, db, pane):
        return "busy (OpenCode is replying)"
    live = cli._tmux_out("display", "-p", "-t", pane, "#{" + cli.QWEN_LIVE + "}").strip() == "1"
    if live and not cli.screen.restart_box_empty(pane):
        return "holding text in its input box (Wai may be typing)"
    return None


def runtime_cmd(args):
    p = cli._parser("runtime", 'mates runtime --reason "<what the checks need, and who asked>"')
    p.add_argument("--reason", required=True)
    a = p.parse_args(args)
    root = cli._lead_root()
    state = cli._load(root)
    base = cli.git_lead(root, "rev-parse", "HEAD").stdout.strip()  # one commit for every read below
    h = runtime.runtime_hash(root, base)
    if h is None:
        cli.die(f"no {runtime.SCRIPT} at HEAD: commit it (`git add -f`), or in a public repo write {runtime.local_script(root)}"
                "; then run mates runtime again")
    db = cli._db(root)
    old = state.get("runtime")
    open_ = []
    for q in state["qwens"]:
        hit = None if q.get("closed") else cli._find(root, state, q)
        if hit is None:
            continue
        why = _not_restartable(q, hit[0], db)
        if why:
            cli.die(f"Qwen pane {q['n']} is {why}; wait, then run mates runtime again")
        q.setdefault("runtime", old)
        open_.append((q, hit[0]))
    print(f"runtime {h} from {base[:12]}: {', '.join(runtime.runtime_files(root, base))}")
    try:
        dest = str(runtime.ensure_runtime(root, base))
    except (RuntimeError, OSError, fsutil.UnsafeDir) as e:
        _log_runtime(root, base, a.reason, h, "failed", [])
        cli.die(f"runtime build failed, panes left as they were: {e}", 1)
    def built(st):  # the top-level runtime, and the old one on entries that had none
        st["runtime"] = dest
        for q, _ in open_:
            e = next((x for x in st["qwens"] if x["n"] == q["n"]), None)
            if e is not None:
                e.setdefault("runtime", old)
    session.update(root, built)
    restarted = []
    for q, pane in open_:
        if q.get("runtime") == dest:
            continue
        why = _not_restartable(q, pane, db)  # again: the build can take minutes
        if why:
            print(f"skipped Qwen pane {q['n']} ({pane}): {why}; run mates runtime again when it is idle")
            continue
        sid = session.opencode_session(q["worktree"], db)
        _restart_pane(root, pane, q, sid, dest)
        q["runtime"] = dest
        cli._change(root, q["n"], lambda e: e.update(runtime=dest))
        restarted.append(q["n"])
        print(f"restarted Qwen pane {q['n']} ({pane}) on runtime {h}" + (" with its chat" if sid else ", new chat"))
    if not restarted and dest == old and all(q.get("runtime") == dest for q, _ in open_):
        print(f"runtime {h} unchanged; no pane restarted")
        return 0
    _log_runtime(root, base, a.reason, h, "accepted", restarted)
    print(f"runtime {h} ready at {dest}: checks and new panes use it")
    return 0


def parallel_cmd(args):
    p = cli._parser("parallel", 'mates parallel on|off --reason "<why>"')
    p.add_argument("mode", choices=["on", "off"])
    p.add_argument("--reason", required=True)
    a = p.parse_args(args)
    root = cli._lead_root()
    cli._load(root)  # refuses with no state
    session.update(root, lambda st: st.update(parallel=a.mode == "on"))
    logrec.write(cli.LOG, {"repo": str(root), "task_id": uuid.uuid4().hex[:12],
                           "route": "parallel", "summary": f"parallel {a.mode}", "reason": a.reason,
                           "outcome": "accepted"})
    print(f"parallel {a.mode}: {a.reason}")
    return 0


def retro(args):
    import retro as r  # imported here: retro reads cli's constants at import
    return r.main(args)
