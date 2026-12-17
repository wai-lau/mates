"""Interrupt and new: stop a Qwen pane's reply, or start a fresh OpenCode session in it,
without touching its task. Leads typed raw tmux into the panes for both before."""
import sys
import time
import uuid

import cli
import logrec
import session


def _pane(n):
    root = cli._lead_root()
    state = cli._load(root)
    q = cli._qentry(state, n)
    return root, q, cli._live_pane(root, state, q)


def interrupt(args):
    """Two Escapes (landing.stop_pane) into a replying pane. An open task stays open: the
    lead then answers or sends back. No load guard: a stop starts no generation."""
    p = cli._parser("interrupt", 'mates interrupt N [--reason "<why>"]')
    p.add_argument("n", type=int)
    p.add_argument("--reason", default="",
                   help="why the reply is stopped (slow, wrong, ...); logged")
    a = p.parse_args(args)
    root, q, pane = _pane(a.n)
    cli._stamp_idle(root, a.n)
    db = cli._db(root)
    if not cli.busy(q, db, pane):
        print(f"Qwen pane {a.n} is idle; nothing to stop")
        return 0
    sent = (q.get("task") or {}).get("paste_ts") or q.get("chat_ts")  # the lead's last message
    ran = {"reply_s": round(time.time() - sent)} if sent else {}
    stopped = cli.stop_pane(q, db, pane)
    why = " ".join(a.reason.split())
    logrec.write(cli.LOG, {
        "repo": str(root), "task_id": uuid.uuid4().hex[:12], "summary": "interrupt",
        "event": "interrupt", "route": "pane", "pane": a.n, "outcome": "closed",
        "reason": ("stopped the reply" if stopped else "the reply went on after two Escapes")
        + (f": {why}" if why else ""), **ran})
    if stopped and not why:
        print('mates: no reason logged; next time add --reason "<slow, wrong, ...>"',
              file=sys.stderr)
    if not stopped:
        print(f"mates: Qwen pane {a.n} is still replying after two Escapes; restart it "
              f"(mates remove {a.n}, then mates add)", file=sys.stderr)
        return 1
    kept = " (its task stays open: answer or send back)" if q.get("task") else ""
    print(f"stopped Qwen pane {a.n}'s reply{kept}")
    return 0


def new(args):
    """Type `/new` into an idle pane with no task (mates send does the same before a brief).
    OpenCode writes the new session's row only with its first message (docs/mates-probe.md),
    so the old row stays the newest until then: the entry forgets the old id and records it as
    left_session, which screen.busy then never reads as this pane's session."""
    p = cli._parser("new", "mates new N [--clear-box]")
    p.add_argument("n", type=int)
    p.add_argument("--clear-box", action="store_true")
    a = p.parse_args(args)
    root = cli._lead_root()
    q = cli._qentry(cli._load(root), a.n)
    if q.get("task"):
        cli.die(f"Qwen pane {a.n} has an open task, and its brief lives in this session: "
                f"merge or discard first")
    root, q, pane = _pane(a.n)
    cli._stamp_idle(root, a.n)
    db = cli._db(root)
    if cli.busy(q, db, pane):  # docs/bugs.md: /new on a busy pane leaves the old reply running
        cli.die(f"Qwen pane {a.n} is busy (OpenCode is replying): mates interrupt {a.n} first")
    cli._refuse_narrow(a.n, pane)
    cli._box_guard(a.n, pane, a.clear_box)
    old = session.opencode_session(q["worktree"], db)
    cli.paste(pane, "/new")

    def apply(e):
        if not e.get("task"):  # a send that raced in owns the session fields now
            e.update(opencode_session=None, left_session=old, chat_ts=None, idle_since=time.time())
    cli._change(root, a.n, apply)
    print(f"started a new OpenCode session in Qwen pane {a.n}")
    return 0
