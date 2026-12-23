"""Wake a repo's idle Claude lead with one line typed into its pane. A doc the lead must keep in
step (the Open Items page of OPEN-QUESTIONS.md) can change with no lead turn to follow: the
nightly retro writes it at 04:30. The lead's prompt hook then names the call that updates the
page (owner rule, 2026-12-23: the page is kept up to date by rule). Typed only into an idle lead
whose input box is empty, so it never mixes with Wai's typing or cuts into a reply."""
import re

import cli
import session

RULE = re.compile(r"^─{3,}")  # the rules around the input box (the top one may carry a name)
PROMPT = "\u276f>\u00a0 "  # the prompt mark and the spaces after it, in an empty box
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


def wake(root, text):
    """Type `text` and Enter into the lead pane of `root` when it is idle with an empty box.
    Returns whether it was typed."""
    try:
        pane = session.find_lead(root)
        if not pane:
            return False
        lines = cli._tmux_out("capture-pane", "-p", "-t", pane).rstrip("\n").splitlines()
        if not idle_and_empty(lines):
            return False
        cli._tmux_out("send-keys", "-t", pane, "-l", text)
        cli._tmux_out("send-keys", "-t", pane, "Enter")
    except (RuntimeError, OSError):
        return False
    return True
