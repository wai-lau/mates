"""Chat with an idle Qwen pane (`mates answer` on a pane with no open task): what a chat must
name, its closing result, the Claude-first condition it shares with send. Also the arguments of
`answer` and its --wait, which serve open tasks too; delegate.answer runs them all."""
import sys
import time
import uuid

import cli
import logwarn
import logrec
import session
import usage

PURPOSE_MAX = 120
LONG_CHAT = 10  # messages: past this, a chat's close should say what it made and how it was checked


def parse(args):
    """The arguments of `mates answer` and its message text (None with --close-chat)."""
    p = cli._parser("answer", 'mates answer N [--sendback] [--wait] [--clear-box] '
                    '[--despite-load | --wait-room] '
                              '"<text>" | N --update "<text>" | N --purpose "<few words>" '
                              '[--why-qwen "<specific reason>"] "<text>" | '
                              'N --close-chat "<result>" [--pieces "<list>"] '
                              '[--checked "<check>"] [--share P]')
    p.add_argument("n", type=int)
    p.add_argument("--sendback", action="store_true")
    p.add_argument("--update", default=None)
    p.add_argument("--clear-box", action="store_true")
    room = p.add_mutually_exclusive_group()
    room.add_argument("--despite-load", action="store_true",
                      help="answer although the machine lacks room for Qwen (logged)")
    room.add_argument("--wait-room", action="store_true",
                      help="wait until the machine has had room for Qwen for 3 minutes, then "
                           "send (run it in the background: it waits up to 30 minutes)")
    p.add_argument("--purpose", help="what a chat (no open task) is for; logged")
    p.add_argument("--why-qwen", help="why a chat needs Qwen while Claude comes first; logged")
    p.add_argument("--close-chat", metavar="RESULT",
                   help="log what the chat came to; sends nothing")
    p.add_argument("--pieces", type=str.strip,
                   help="with --close-chat: the pieces the chat finished")
    p.add_argument("--checked", type=str.strip, help="with --close-chat: the check you ran on them")
    p.add_argument("--share", type=int, choices=range(101), metavar="P",
                   help="with --close-chat: the share (0-100) of the work Qwen completed")
    p.add_argument("--wait", action="store_true", help="wait until the pane is idle, then send")
    p.add_argument("--wait-timeout", type=float, metavar="S",
                   help="seconds --wait waits (default: as mates wait)")
    p.add_argument("text", nargs="*")
    a = p.parse_intermixed_args(args)  # the text may come before or after the options
    if a.wait_timeout is not None and not a.wait:
        cli.die("--wait-timeout goes with --wait")
    if a.close_chat is not None:
        return a, None
    if a.pieces is not None or a.checked is not None or a.share is not None:
        cli.die("--pieces, --checked and --share go with --close-chat")
    if a.update is not None:
        if a.text or a.sendback:
            cli.die("--update takes its own text and is not a sendback: "
                    'mates answer N --update "<text>"')
        return a, a.update
    if not a.text:
        cli.die('mates answer N [--sendback] "<text>"')
    return a, " ".join(a.text)


def claude_first(root, h):
    """Why Claude takes new work before Qwen at usage `h` (usage.read): the start of send's and a
    chat's refusal. None when Qwen may take it."""
    if cli.loadguard.qwen_always(root):  # runs Qwen whenever it needs (owner decision, 2026-12-13)
        return None
    if h.get("claude_first") and not h.get("endgame"):
        # Claude first (owner rule, 2026-12-07): more than a day of usage under the pace line
        return (f"Claude first: {h['left']:.1f}% of the week's usage is under the pace line "
                "(more than a day)")
    if h.get("endgame") and h.get("on"):
        # Turbo mode (owner rule, 2026-11-24: move all workloads out of Qwen into Claude subagents
        # during this time): the last hours before the weekly reset, unused Claude usage is lost
        # at the reset, so Claude subagents do the work Qwen would have done.
        return (f"turbo mode: {h['to_reset'] / 3600:.1f} h to the weekly reset and Claude usage "
                "is under the pace line")
    return None


def guard(a, root, task):
    """The refusals only a chat has (no open task): it names its purpose, and while Claude comes
    first also why it needs Qwen (owner rule, 2026-12-15: Claude first also covers lead-started
    work done by chat, unless it needs Qwen for a specific reason)."""
    if task:
        if a.purpose is not None or a.why_qwen is not None:
            cli.die(f"Qwen pane {a.n} has an open task, and --purpose and --why-qwen are only for "
                    "a chat: leave them out to answer the task")
        return
    purpose = (a.purpose or "").strip()
    if not 0 < len(purpose) <= PURPOSE_MAX or len(purpose.splitlines()) > 1:
        cli.die(f"Qwen pane {a.n} has no open task, so this is a chat, and a chat needs "
                f'--purpose "<few words>" (one line of 1 to {PURPOSE_MAX} characters)')
    if a.why_qwen is not None and not a.why_qwen.strip():
        cli.die('--why-qwen needs a reason: --why-qwen "<specific reason>"')
    first = claude_first(root, usage.read(cwd=root))
    if first and a.why_qwen is None:
        cli.die(f"{first}, so give this to a Claude subagent instead of a Qwen chat; if it needs "
                'Qwen for a specific reason, add --why-qwen "<specific reason>"')


def _log(root, n, event, **fields):
    logrec.write(cli.LOG, {"repo": str(root), "task_id": uuid.uuid4().hex[:12], "event": event,
                           "route": "pane", "pane": n, "outcome": "closed", **fields})


def send(a, root, pane, text):
    """An answer to a pane with no open task (owner decision, 2026-12-13): the text goes in plain
    (ASK_SUFFIX names question.md and tests, which a chat has none of); no task bookkeeping. The
    log row holds the purpose and the message's length, never the message."""
    _warn_unchecked(root, a.n)
    ts = time.time()
    cli._change(root, a.n, lambda e: e.update(chat_ts=ts))  # busy() and wait count from this paste
    cli.paste(pane, f"[from Claude] {text}")
    cli._change(root, a.n, lambda e: e.update(chat_count=(e.get("chat_count") or 0) + 1))
    why = {} if a.why_qwen is None else {"why_qwen": a.why_qwen.strip()}
    _log(root, a.n, "chat", summary=a.purpose.strip(), reason="chat with an idle pane",
         message_chars=len(text), **why)
    print(f"answered Qwen pane {a.n} (chat: no open task)")
    return 0


def close(a, root):
    """`answer N --close-chat "<result>"`: one row with what the chat came to and how many
    messages it took since the last close. Touches only the saved entry, never the pane."""
    if a.text or a.sendback or a.update is not None or a.wait or a.purpose is not None \
            or a.why_qwen is not None:
        cli.die("--close-chat stands alone and sends nothing: "
                'mates answer N --close-chat "<result>"')
    result = " ".join(a.close_chat.split())
    if not result:
        cli.die('--close-chat needs a result: mates answer N --close-chat "<result>"')
    cli._qentry(cli._load(root), a.n)
    counts = []

    def apply(e):  # under the state lock: no chat is counted twice or lost between read and reset
        if e.get("task"):
            cli.die(f"Qwen pane {a.n} has an open task: merge or discard it, then close the chat")
        if not e.get("chat_count"):
            cli.die(f"Qwen pane {a.n} has no chat to close")
        counts.append(e["chat_count"])
        judged = {k: v for k, v in (("pieces", a.pieces), ("checked", a.checked),
                                    ("qwen_share", a.share)) if v not in (None, "")}
        _log(root, a.n, "chat-result", summary=result, reason="closed the chat",
             chat_messages=counts[0], **judged)
        e["chat_count"] = e["chat_unclosed"] = 0
    cli._change(root, a.n, apply)
    if not counts:
        cli.die(f"there is no Qwen pane {a.n}")
    print(f"closed the chat with Qwen pane {a.n} ({counts[0]} messages)")
    if a.checked and (hit := logwarn.FUTURE_CHECK.search(a.checked)):
        print(f'mates: --checked says "{hit[0]}": a check still to come is not one you ran',
              file=sys.stderr)
    given = (("--pieces", a.pieces), ("--checked", a.checked), ("--share", a.share))
    missing = [f for f, v in given if v in (None, "")]
    if missing and counts[0] >= LONG_CHAT:
        print(f"mates: a chat of {counts[0]} messages is work to judge like a task; next time add "
              f"{', '.join(missing)}", file=sys.stderr)
    return 0


def unclosed_notice(root):
    """One line per pane the idle close ended with a chat that has no result yet, or "". Reads the
    state itself: cli._load refuses a repo without one, and every refusal is logged."""
    state = session.load(root) or {}
    return "\n".join(
        f"mates: Qwen pane {q['n']} closed unused after a chat of {q['chat_unclosed']} message(s) "
        f'with no result logged: mates answer {q["n"]} --close-chat "<result>"'
        for q in state.get("qwens", []) if q.get("chat_unclosed") and not q.get("task"))


def _warn_unchecked(root, n):
    """A chat right after `mates send` refused over unmerged work skips the check and the diff that
    send would have led to: say so. Only while that work is still there."""
    if not cli._qentry(cli._load(root), n).get("send_refused"):
        return
    try:
        dirty = cli.worktree_dirty(root, n)
    except cli.GitError:
        return
    if dirty:
        print(f"mates: send was refused on Qwen pane {n} over unmerged work, and this chat goes "
              f"unchecked (no check, no diff): mates merge {n} or mates discard {n}, then mates "
              "send, gives the job both", file=sys.stderr)


# --- answer --wait --------------------------------------------------------------------------

def work(q):
    """What pane entry `q` is on: its task and attempt, or None (a chat)."""
    t = q.get("task")
    return (t["id"], t.get("attempts")) if t else None


def refuse_changed(n, before, q):
    """Die unless entry `q`, just read, is still on the work it had when `answer --wait` began:
    the message was written for that."""
    if work(q) != before:
        cli.die(f"Qwen pane {n}'s task changed while this waited (merged, discarded, replaced or "
                "sent again); nothing was sent")


def wait_form(a):
    """The command that waits for the pane, then sends. Placeholders, not the lead's words:
    refusals are logged (feedback.py), and a message's text never is."""
    out = ["mates answer", str(a.n), "--wait"]
    out += [f for f, on in (("--sendback", a.sendback), ("--clear-box", a.clear_box),
                            ("--despite-load", a.despite_load),
                            ("--wait-room", a.wait_room)) if on]
    out += ['--purpose "<few words>"'] if a.purpose is not None else []
    out += ['--why-qwen "<specific reason>"'] if a.why_qwen is not None else []
    out += ["--update"] if a.update is not None else []
    return " ".join([*out, '"<text>"'])


def wait_idle(a, root, before):
    """Poll until pane a.n reads idle twice in a row (as `mates wait`: one capture can miss the
    spinner). The state is read again each time. False on timeout; dies when the pane went away
    or is on other work than `before`."""
    limit = cli.WAIT_DEFAULT_S if a.wait_timeout is None else a.wait_timeout
    deadline = time.time() + limit
    db = cli._db(root)
    idle = 0
    while True:
        state = cli._load(root)
        q = cli._qentry(state, a.n)
        refuse_changed(a.n, before, q)
        pane = cli._live_pane(root, state, q)
        # `since` the last paste: right after one, the old finished reply must not read idle
        since = (q.get("task") or {}).get("paste_ts") or q.get("chat_ts") or 0
        idle = 0 if cli.busy(q, db, pane, since) else idle + 1
        if idle >= 2:
            return True
        if time.time() >= deadline:
            print(f"mates: Qwen pane {a.n} was still replying after {limit:g} s; "
                  "nothing was sent", file=sys.stderr)
            return False
        time.sleep(min(cli.WAIT_POLL_S, max(0.0, deadline - time.time())))
