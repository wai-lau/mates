"""Reading and typing to OpenCode panes: busy detection, input box reading, screen captures."""
import os
import subprocess
import sys
import time
from pathlib import Path
import re

import cli
import layout
import session

# placeholder `Ask anything… "<example>"` (`Run a command… "…"` in shell mode, which is
# not empty input); typed text replaces it. Looked for on every visible line: a fresh
# session draws the box mid-pane, under the logo (seen in Wai's first real run). The
# opening quote of the example is part of the rule, so chat text that merely says
# "Ask anything..." does not count as an empty box.
INPUT_EMPTY = re.compile(r'Ask anything(…|\.\.\.) "')
# The footer while a reply runs: "esc interrupt", then "esc again to interrupt" once one Escape
# has armed the interrupt (the reply goes on until a second press).
ESCAPE_INTERRUPT = re.compile(r'esc\s+(?:again\s+to\s+)?interrupt')
SPIN_GLYPHS = re.compile(r"[⬝■]{4,}")
ESCAPE_AGAIN = re.compile(r'esc\s+again\s+to\s+interrupt')


def _box_border(lines):
    """Index of the input box's bottom border (`╹▀▀▀`, the last one on screen), or None."""
    return max((i for i, line in enumerate(lines) if line.lstrip().startswith("╹▀")), default=None)


def _footer(lines, border):
    """The footer under the input box, its lines joined: in a narrow pane the spinner wraps
    across two. Only the footer counts, so chat text that quotes the words does not."""
    return " ".join(lines[border + 1:] if border is not None else lines[-3:])


# OpenCode's side panel (session title, context, cost) stays open (owner rule, 2026-11-18: always have the
# right pane open for Qwen like now, taking priority over the chat window; ctrl+x b is the shortcut to open
# the panel if the pane is ever resized too small to have both). With the
# panel hidden, OpenCode 1.19.5 moves the context figure ("37.9K (5%)") into the footer. But a
# wide, short pane (168x26, 2026-11-18) shows the figure there with the panel open too, and then
# the panel's own last line, "• OpenCode 1.19.5", sits at the end of the same row: reading that
# as hidden pressed Ctrl+X B on every poll, and the panel flickered open and shut.
PANEL_HIDDEN = re.compile(r"\d+(?:\.\d+)?K \(\d")
PANEL_OPEN = re.compile(r"• OpenCode \d")


def _panel_hidden(footer):
    return bool(PANEL_HIDDEN.search(footer)) and not PANEL_OPEN.search(footer)


def ensure_panel(pane, lines):
    """Press Ctrl+X B when a chat shows with its side panel hidden; True if it pressed. The
    start screen (no chat yet) has no panel and is left alone."""
    border = _box_border(lines)
    if border is None or not _panel_hidden(_footer(lines, border)):
        return False
    cli._tmux_out("send-keys", "-t", pane, "C-x", "b")
    return True


def _spinner(lines, border):
    """OpenCode's spinner footer: its progress glyphs (a run of ⬝ and ■; the idle footer shows
    the folder there), or the words "esc interrupt" / "esc again to interrupt". The glyphs
    count on their own because a narrow pane wraps the words mid-word beside other columns
    (2026-11-17, 63 columns: "esc" / "interr" / "upt")."""
    footer = _footer(lines, border)
    return bool(SPIN_GLYPHS.search(footer) or ESCAPE_INTERRUPT.search(footer))


def _screen(pane):
    return cli._tmux_out("capture-pane", "-p", "-t", pane).splitlines()


def screen_busy(pane):
    """True when the spinner shows: OpenCode is working whatever the database says."""
    lines = _screen(pane)
    return _spinner(lines, _box_border(lines))


def _pane_started(pane):
    """When the process now in `pane` started (epoch s), or 0 when that cannot be read."""
    try:
        pid = int(cli._tmux_out("display", "-p", "-t", pane, "#{pane_pid}").strip())
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        boot = next(int(line.split()[1]) for line in Path("/proc/stat").read_text().splitlines()
                    if line.startswith("btime "))
        return boot + int(fields[19]) / os.sysconf("SC_CLK_TCK")  # field 22, starttime
    except (RuntimeError, ValueError, OSError, IndexError, StopIteration):
        return 0


def idle_line(q, db, pane, sid):
    """What `wait` prints for an idle pane. A task whose reply was cut off by a restart of the pane
    or the machine gets a second line: the pane is back with its old chat, and nothing goes on."""
    last = session.opencode_mid_reply(sid, db) if q.get("task") else None
    if last is None or last >= _pane_started(pane):
        return "idle"
    n = q["n"]
    return (f"idle\nmates: Qwen pane {n} started again in the middle of this task's reply, so "
            "nothing runs there now; its edits are kept. To go on, send the goal, files and check "
            f'whole: mates answer {n} --sendback "<text>"')


def busy(q, db, pane, since=0, sid=None, lines=None):
    """The one busy rule (send, answer, check, wait). The spinner on screen means busy.
    Without it, with OpenCode's input box or its side panel on screen and mates' last paste
    over PASTE_GRACE_S old,
    busy means the chat is mid-reply in the database (session.opencode_mid_reply) by the
    OpenCode now in the pane and within MID_REPLY_S: a screen read can miss the spinner
    (human-music, 2026-11-16: wait said idle mid-reply), while a killed pane's unfinished
    reply or a stray write to an old session must not read busy. Right after a paste, or
    with neither on screen, the database rule decides (messages since `since`). `lines`: a
    capture of the pane just taken."""
    lines = _screen(pane) if lines is None else lines
    border = _box_border(lines)
    if _spinner(lines, border):
        return True
    paste = (q.get("task") or {}).get("paste_ts") or q.get("chat_ts")
    left = q.get("left_session")  # the session `mates new` left (panectl.new)
    if sid is None or sid == left:  # a send --continue after it records the old id
        sid = session.opencode_session(q["worktree"], db)
        sid = None if sid == left else sid  # the new one has no row before its first message
    drawn = border is not None or _panel_covers(lines, border)
    if drawn and not (paste and time.time() - paste < cli.PASTE_GRACE_S):
        last = session.opencode_mid_reply(sid, db)
        return last is not None and time.time() - last < cli.MID_REPLY_S and last >= _pane_started(pane)
    if sid is None and not since:
        return False  # no session yet and no paste to wait for
    return session.opencode_state(sid, db, since) == "busy"


def input_text(pane):
    """The text in the OpenCode input box of `pane`: "" when empty, else the ┃ rows above
    the box's status row (which sits on the box's bottom border), stripped and joined by
    newlines; None when the screen cannot be read as a box. A fresh session shows the
    placeholder (empty). A used one shows only blank rows. Past user messages higher up
    share the ┃ gutter but end at a blank line."""
    lines = cli._tmux_out("capture-pane", "-p", "-t", pane).splitlines()
    if any(INPUT_EMPTY.search(line) for line in lines):
        return ""
    border = _box_border(lines)
    # Only the box's own columns: a wide pane prints a side column (path, branch) past the end of the border.
    end = len(lines[border].rstrip()) if border is not None else 0
    if border is None or border < 1 or not lines[border - 1][:end].lstrip().startswith("┃"):
        return None
    rows = []
    for line in reversed(lines[:border - 1]):  # up from the status row
        s = line[:end].lstrip()
        if not s.startswith("┃"):
            break
        rows.append(s[1:].strip())
    if not rows:
        return None
    return "\n".join(reversed(rows)).strip()


def input_empty(pane):
    """True when the OpenCode input box in `pane` holds no typed text. An unreadable screen
    reads as not empty (fail closed: never paste over what Wai is typing)."""
    return input_text(pane) == ""


def restart_box_empty(pane):
    """`input_empty` for a command that restarts the pane after it: a side panel that hides the box
    is closed for the look (Ctrl+X B) and opened again at once, whatever the box held, so no key
    reaches the qwen started next. `input_empty` itself presses nothing: the watcher asks it every
    minute."""
    if not _chat_squeezed(_screen(pane)):
        return cli.input_empty(pane)
    cli._tmux_out("send-keys", "-t", pane, "C-x", "b")
    try:
        time.sleep(cli.PANEL_REDRAW_S)
        return cli.input_empty(pane)
    finally:
        cli._tmux_out("send-keys", "-t", pane, "C-x", "b")


BOX_TEXT_SHOWN = 2000  # characters of the box's text a refusal prints
BSPACE_MARGIN = 20  # extra Backspaces past the text: the rows may hide spaces and newlines
BSPACE_CHUNK = 200  # keys per tmux send-keys call


# A chat squeezed by OpenCode's side panel (owner rule, 2026-11-18: close the pane, send the work, then
# reopen the pane): the panel keeps about 44 columns and the chat shrinks, and under CHAT_MIN columns the
# input box cannot be read (its placeholder is cut and reads as typed text). _box_guard then
# closes the panel (Ctrl+X B) for this command; send and answer reopen it when they finish.
CHAT_MIN = 30
PANEL_REDRAW_S = 0.6
BOX_WAIT_S = 30  # how long _read_box waits for an input box that cannot be read
START_WAIT_S = 120  # and at least until the pane is this old: qwen first frees the card
_PANELS_CLOSED = set()


def _panel_covers(lines, border):
    """True when the side panel hides the whole chat, as it does in a pane of 41 columns: then
    neither the input box nor the spinner is on screen, though OpenCode runs."""
    return border is None and any(PANEL_OPEN.search(line) for line in lines)


def _chat_squeezed(lines):
    border = _box_border(lines)
    if border is None:
        return _panel_covers(lines, border)
    if _panel_hidden(_footer(lines, border)):
        return False
    return len(lines[border].strip()) < CHAT_MIN


def _focus_lead():
    """Make the lead the active pane of its window: the tmux tab shows the active pane's title
    (owner rule, 2026-11-18: after using a Qwen pane, always refocus the Leader pane so the tmux titles are
    accurate). It never switches the window Wai is looking at."""
    import contextlib
    with contextlib.suppress(Exception):
        lead = session.find_lead(cli._lead_root())
        if lead:
            cli._tmux_out("select-pane", "-t", lead)


def _reopening_panels(fn):
    """send and answer: reopen any panel _box_guard closed, then refocus the lead, however the
    command ends."""
    import contextlib
    def run(args):
        try:
            return fn(args)
        finally:
            for pane in sorted(_PANELS_CLOSED):
                with contextlib.suppress(RuntimeError):
                    cli._tmux_out("send-keys", "-t", pane, "C-x", "b")
            _PANELS_CLOSED.clear()
            _focus_lead()
    run.__name__, run.__doc__ = fn.__name__, fn.__doc__
    return run


def _read_box(n, pane):
    """(the text in the input box, whether it took a wait). A pane opened a moment ago has not
    drawn its box yet (the retro for 12-25: refused, then fine 20 s later), so an unreadable one is
    read again for up to BOX_WAIT_S, and until the pane is START_WAIT_S old; None when it still
    cannot be read. A chat squeezed by the side panel gets the panel closed first (send and answer
    reopen it)."""
    waited, limit = 0, cli.BOX_WAIT_S
    while True:
        if pane not in _PANELS_CLOSED and _chat_squeezed(_screen(pane)):
            cli._tmux_out("send-keys", "-t", pane, "C-x", "b")
            _PANELS_CLOSED.add(pane)
            time.sleep(cli.PANEL_REDRAW_S)
        text = input_text(pane)
        if text is not None or waited >= limit:
            return text, waited > 0
        if not waited:
            limit = max(limit, round(_pane_started(pane) + START_WAIT_S - time.time()))
            print(f"mates: the input box of Qwen pane {n} cannot be read yet; trying for up to "
                  f"{limit} s", file=sys.stderr)
        time.sleep(1)
        waited += 1


def _box_guard(n, pane, clear):
    """Die unless the input box of Qwen pane n is empty. With `clear`, delete its text first
    (Backspace presses, as a typist would: OpenCode's kill-line and select-all keys are
    version-dependent and Ctrl-C quits an empty prompt, while Backspace works the same on
    every version and the e2e fake) and refuse if it is still not empty. Without, refuse
    with the text, so the lead can carry what matters and run again with --clear-box."""
    text, waited = _read_box(n, pane)
    if waited and screen_busy(pane):  # the callers looked before the wait
        cli.die(f"Qwen pane {n} is busy (OpenCode is replying); wait for it")
    if text == "":
        return
    if text is not None and clear:
        left = len(text) + BSPACE_MARGIN
        while left > 0:
            k = min(left, BSPACE_CHUNK)
            cli._tmux_out("send-keys", "-t", pane, *["BSpace"] * k)
            left -= k
        if cli.input_empty(pane):
            return
        cli.die(f"Qwen pane {n} still has text in its input box after --clear-box; not pasting over it")
    if text is None:
        cli.die(f"Qwen pane {n}: the input box still cannot be read (not pasting "
                "over what may be typed); try again")
    cli.die(f"Qwen pane {n} has text in its input box (Wai may be typing); not pasting over it. "
        f"Its text:\n{cli.shown(text)[:BOX_TEXT_SHOWN]}\n"
        "Carry anything that matters into your own message, then run the same command again "
        "with --clear-box to delete the text and send. Do not wait on it.")


def paste(pane, text):
    """Deliver `text` to `pane` as one message: load a buffer, paste it bracketed
    (and delete it), then Enter (Task 0's measured recipe)."""
    buf = f"mates-{pane.lstrip('%')}"
    for args, inp in ((("load-buffer", "-b", buf, "-"), text),
                      (("paste-buffer", "-p", "-d", "-b", buf, "-t", pane), None),
                      (("send-keys", "-t", pane, "Enter"), None)):
        r = subprocess.run([layout.TMUX, *args], input=inp, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"tmux {args[0]} failed: {r.stderr.strip()}")
