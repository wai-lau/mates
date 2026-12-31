"""Wake a repo's idle Claude lead with one line typed into its pane. A doc the lead must keep in
step (the Open Items page of OPEN-QUESTIONS.md) can change with no lead turn to follow: the
nightly retro writes it at 04:30. The lead's prompt hook then names the call that updates the
page (owner rule, 2026-12-23: the page is kept up to date by rule). Typed only into an idle lead
whose input box is empty, so it never mixes with Wai's typing or cuts into a reply."""
import os
import re

import chats
import cli
import session

RULE = re.compile(r"^─{3,}")  # the rules around the input box (the top one may carry a name)
PROMPT = "\u276f>\u00a0 "  # the prompt mark and the spaces after it, in an empty box
LINE_MAX = 300
SUGGESTED = re.compile(r"\x1b\[2m.*?(?:\x1b\[(?:0|22)m|$)")  # dim: a prompt it proposes
ESCAPE = re.compile(r"\x1b\][^\x1b\x07]*(?:\x1b\\|\x07)|\x1b\[[0-9;:?]*[A-Za-z]")
BUSY = re.compile(r"esc to\b")  # "esc to interrupt" (cut at the pane's width) while it works


def idle_and_empty(lines):
    """Whether a captured Claude Code screen shows an idle session with an empty input box. Any
    screen it cannot read (a dialog, no box) counts as not: the wake is then skipped."""
    rules = [i for i, line in enumerate(lines) if RULE.match(line)]
    if len(rules) < 2:
        return False
    top, bottom = rules[-2], rules[-1]
    box = lines[top + 1:bottom]
    if not box or any(line.strip(PROMPT) for line in box):
        return False
    return not any(BUSY.search(line) for line in lines[bottom:])


def plain(screen):
    """The lines of a screen captured with its colours, as text. A prompt that Claude Code proposes
    in the empty box is dim, and left out: nobody typed it, and typing replaces it."""
    return [ESCAPE.sub("", SUGGESTED.sub("", line)) for line in screen.rstrip("\n").splitlines()]


def wake(root, text):
    """Type `text` and Enter into the lead pane of `root` when it is idle with an empty box.
    Returns whether it was typed."""
    try:
        pane = session.find_lead(root)
    except (RuntimeError, OSError):
        return False
    return bool(pane) and type_into(pane, text)


def type_into(pane, text):
    """wake() for a pane. One that is scrolled back (tmux's copy mode) would take the keys as
    commands of its own, so it counts as in use."""
    try:
        if cli._tmux_out("display-message", "-p", "-t", pane, "#{pane_in_mode}").strip() != "0":
            return False
        if not idle_and_empty(plain(cli._tmux_out("capture-pane", "-e", "-p", "-t", pane))):
            return False
        cli._tmux_out("send-keys", "-t", pane, "-l", text)
        cli._tmux_out("send-keys", "-t", pane, "Enter")
    except (RuntimeError, OSError):
        return False
    return True


def command(args):
    """`mates wake`: a script (a timer, a log watcher) sends an idle lead to what it found. Exit
    0: typed; 1: not now, try again later. A chat that mates closed for being idle is opened first,
    so that no alert is lost by that. Claude Code records a typed line as the owner's, so it
    starts with "[mates wake from NAME]": then no chat takes it for her words, nor does
    ownwork.typed. The Envoy's chat is refused, as her answers are looked up there."""
    import autoclose  # lazy: it imports this module
    p = cli._parser("wake", 'mates wake <folder in ~/src> "<line>" --from NAME')
    p.add_argument("folder")
    p.add_argument("line")
    p.add_argument("--from", dest="sender", required=True, help="the script's name: lag-watch")
    a = p.parse_args(args)
    if os.environ.get("CLAUDECODE") == "1":
        cli.die("mates wake is for scripts: a chat writes to another one with SendMessage")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,30}", a.sender):
        cli.die("--from is the script's name: letters, digits, spaces and _.- only")
    line = f"[mates wake from {a.sender}] {chats._line(a.line, LINE_MAX + 1)}"
    if not a.line.strip() or len(" ".join(a.line.split())) > LINE_MAX:
        cli.die(f"the line has 1 to {LINE_MAX} characters: put the details in a file and name it")
    root = chats._resolve(a.folder)
    row = autoclose.closed().get(str(root))
    if row and not any(r["cwd"] == str(root) for r in chats.live()):
        chats.start(root, row["tmux"])
    if wake(root, line):
        print(f"mates: woke the chat of {root}")
        return 0
    why = "is busy or has text in its input box" if session.find_lead(root) else "is not open"
    print(f"mates: not now, the chat of {root} {why}; try again later")
    return 1
