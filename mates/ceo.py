"""The Envoy: the Claude session that `claude` or `mates` starts in ~/src itself (owner rule,
2026-12-24: one agent there that manages the chats of all the subfolders). It is not a repo's lead:
no Qwen panes, no task commands, its own prompt (ceo.md). It sees the chats with `mates chats`
(chats.py), starts one with `mates open`, and routes work to them with Claude Code's messages."""
import copy
import os
import sys
from pathlib import Path

import away
import chats
import cli
import launch
import layout
import session

PROMPT = Path(__file__).resolve().parent / "ceo.md"
TITLE = chats.CEO[0]
# Its first message: left at an empty prompt it would watch nothing until the owner typed.
FIRST = ("[mates] You have just been started. Run `mates chats` and `mates priority`, tell Wai "
         "what waits on her and what is going on, then start `mates watch` in the background.")
# the rest work on a repo
COMMANDS = {"launch", "chats", "open", "watch", "priority", "followers", "feedback",
            "cloud", "wall-say", "autoclose", "stay"}


def is_root(folder):
    """Whether `folder` is ~/src itself, as a plain folder of projects (not a repo of its own)."""
    folder = Path(folder).resolve()
    return folder == chats.src() and not (folder / ".git").exists()


def refuse(cmd):
    """Stop a command that works on a repo: from ~/src, git would name the repo around it."""
    if cmd not in COMMANDS and is_root(os.environ.get("MATES_ROOT") or os.getcwd()):
        cli.die(f"`mates {cmd}` works on one repo, and this is {chats.src()}: message that repo's "
                "chat (mates chats lists them, mates open <folder> starts one)")


def _prompt():
    private = Path.home() / ".claude" / "private.md"
    files = [PROMPT, private] if os.access(private, os.R_OK) else [PROMPT]
    return b"".join(f.read_bytes() for f in files).decode("utf-8", "replace").rstrip("\n")


def start(args):
    """`mates launch` in ~/src: tag the pane and print The Envoy's claude argv. The conversation
    comes back unless --fresh. bin/mates adds its own note after a crash or /restart
    (MATES_RELAUNCH); any other start gets FIRST, unless the owner gave claude arguments."""
    fresh, _, claude_args = launch._parse_launch(args)
    pane = os.environ.get("TMUX_PANE") or cli.die("launch runs in a tmux pane (use bin/mates)")
    root, warnings = str(chats.src()), []
    old = session.load(root)
    state = {**(copy.deepcopy(old) if old else session.new_state(root)), "claude_title": TITLE}
    session_args = launch._claude_plan(state, root, old is not None and not fresh, warnings,
                                       chats.CEO)
    if "-n" not in session_args:  # a resumed one, which may have been renamed
        session_args += ["-n", TITLE]
    for w in warnings:
        print(w, file=sys.stderr)
    session.tag_pane(pane, root, "lead")
    r = layout._tmux("set-option", "-w", "-t", pane, "@mates-window", session.repo_key(root))
    if r.returncode != 0:
        cli.die(f"tmux set-option @mates-window failed: {r.stderr.strip()}", 1)
    session.save(root, state)
    if not claude_args and os.environ.get("MATES_RELAUNCH") != "1":
        claude_args = ["--", FIRST]
    argv = launch._claude_argv(root, session_args, claude_args, "MATES_CEO=1", _prompt(),
                               away.settings())
    sys.stdout.buffer.write(b"".join(a.encode() + b"\0" for a in argv))
    sys.stdout.flush()
    return 0
