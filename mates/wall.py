"""`mates wall-say`: what Wai types on the wall's keyboard goes into The Envoy's chat as her words
(owner rule, 2026-12-29: F2 on the wall switches its chat between Exec and The Envoy). The wall's
own service runs it, with the text on stdin; the wall itself gets no key to this machine.

It is typed as a person would, so Claude Code records it as hers and wai_said.py finds it. The
wall's computer is a portable one, so each text starts with a mark: HOME when the service is sure
that it came over her home network, then it counts as typed here; else AWAY, and away.py
refuses The Envoy, in the turn that answers it, every tool that could do harm. AWAY is also the
mark all texts had before there were two, so an old text, an old service or a mistake never counts
for more.

It is pasted, never sent as keys, so that no part of it can press one: a permission prompt that
opens meanwhile ignores a paste. The one key pressed is Enter, and tmux itself presses it, only
while the cursor still stands where it did when the text was last read."""
import fcntl
import json
import os
import re
import subprocess
import sys
import time
import unicodedata

import away
import chats
import cli
import layout
import leadwake
import session
import shrink
from away import AWAY, HOME

TEXT_MAX, LINES_MAX = 2000, 20
# Claude Code folds a paste over some 800 characters or 3 lines away as "[Pasted text]" and tells
# the chat that its words may not be the user's (measured 2026-12-29), so it goes in pieces.
# A line break inside a paste is one in the box, and does not send it.
PIECE = 400
SHOWN_S = 3       # for a piece to show in the input box
FOUND_S = 12      # for the text to show in the transcript
NOT_NOW, BAD_TEXT, UNSURE = 1, 2, 3
BUF = "mates-wall"
CURSOR = "#{cursor_x}.#{cursor_y}.#{cursor_flag}.#{pane_in_mode}"


class No(Exception):
    """Why it did not go: one line for the wall, and the exit code."""
    def __init__(self, why, code=NOT_NOW):
        super().__init__(why)
        self.code = code


def clean(raw, mark=AWAY):
    """`raw` as printable text with `mark` in front. Of the control characters only line breaks
    stay, at most two in a row. An "@" that starts a word becomes the wide one: Claude Code would
    attach the file it names."""
    lines = [" ".join("".join(c if c.isprintable() else " " for c in line).split())
             for line in unicodedata.normalize("NFC", raw).split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not text:
        raise No("there is no text", BAD_TEXT)
    if len(text) > TEXT_MAX:
        raise No(f"the text is over {TEXT_MAX} characters", BAD_TEXT)
    if text.count("\n") >= LINES_MAX:
        raise No(f"the text is over {LINES_MAX} lines", BAD_TEXT)
    return mark + re.sub(r"(?<!\w)@", "\uff20", text)


def pieces(text):
    """`text` cut into pastes: each line with the breaks before it, a long one inside plain words
    where it can. A space at the end of a paste may get lost, and after a last word "/comp" the box
    would show how that command goes on, so a line that ends in one gets a space."""
    out = []
    spaced = re.sub(r"((?:^|\s)/\S*)\n", r"\1 \n", text)
    for line in re.findall(r"\n*[^\n]+", spaced):
        while len(line) > PIECE:
            cut = next((i for i in range(PIECE, PIECE // 2, -1)
                        if line[i] != " " and re.search(r"(?:^|\s)\w+$", line[:i])), PIECE)
            out.append(line[:cut])
            line = line[cut:]  # noqa: PLW2901 (the rest of it)
        out.append(line)
    return out


def ceo():
    """(the record, the tmux pane) of the one chat in ~/src with a name in chats.CEO."""
    found = [r for r in chats.running()
             if r["cwd"] == str(chats.src()) and r.get("name") in chats.CEO]
    if len(found) != 1:
        raise No("more than one chat is The Envoy" if found else "The Envoy is not running")
    pane = shrink.pane_of(found[0])
    if pane is None:
        raise No("The Envoy is not in this computer's tmux")
    return found[0], pane


def _squeezed(text):
    return re.sub(r"\s+", "", text)


def look(rec, pane):
    """(what is in the input box, less its spaces; where the cursor is). Raises No on any screen
    but the plain input line: a prompt, a menu, another mode, one that is scrolled back."""
    if next((r.get("status") for r in chats.running() if r["pid"] == rec["pid"]), None) \
            in (None, "waiting"):
        raise No("a prompt is open on the computer")
    at = cli._tmux_out("display-message", "-p", "-t", pane, CURSOR).strip()
    if not at.endswith(".0"):
        raise No("The Envoy is scrolled back on the computer")
    lines = leadwake.plain(cli._tmux_out("capture-pane", "-e", "-p", "-t", pane))
    rules = [i for i, line in enumerate(lines) if leadwake.RULE.match(line)]
    box = lines[rules[-2] + 1:rules[-1]] if len(rules) > 1 else []
    if not box or not box[0].startswith("\u276f"):
        raise No("a prompt or a menu is open on the computer")
    return _squeezed("".join([box[0][1:], *box[1:]])), at


def _if_still(pane, at, command, *args):
    """Let tmux run `command` on the pane only while its cursor is still at `at`: tmux compares and
    acts in one step, so nothing can open on the screen in between. Without its own -t, in front of
    the `args`, a command would act on the pane that is shown."""
    do = " ".join([command, "-t", pane, *args, ";", "display-message", "-p", "yes"])
    out = cli._tmux_out("if-shell", "-F", "-t", pane, f"#{{==:{CURSOR},{at}}}", do,
                        "display-message -p no")
    return out.strip() == "yes"


def _paste(rec, pane, piece, before):
    """Paste `piece` behind `before`, what is in the box (both less their spaces), and wait until
    it shows. A box that shows only its last rows is compared by those."""
    for _ in range(5):
        there, at = look(rec, pane)
        if there != before and not (there and before.endswith(there)):
            raise No("something is typed there")
        subprocess.run([layout.TMUX, "load-buffer", "-b", BUF, "-"], input=piece.encode(),
                       check=True, capture_output=True)
        if _if_still(pane, at, "paste-buffer", "-p", "-d", "-b", BUF):
            break
        time.sleep(0.1)
    else:
        raise No("The Envoy's screen does not hold still")
    want, end = before + _squeezed(piece), time.time() + SHOWN_S
    try:
        while time.time() < end:
            there, _ = look(rec, pane)
            if there and there != before and want.endswith(there):
                return want
            time.sleep(0.05)
    except No as e:  # it opened just now, with the text in the box behind it
        raise No(str(e), UNSURE) from e
    raise No("the box shows something else", UNSURE)


def _enter(rec, pane, want):
    for _ in range(5):
        there, at = look(rec, pane)
        if not there or not want.endswith(there):
            raise No("something else is typed there")
        if _if_still(pane, at, "send-keys", "Enter"):
            return
        time.sleep(0.1)
    raise No("The Envoy's screen does not hold still")


def _said(raw):
    """What a person typed in this transcript line, sent at once or queued while the chat works."""
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    if d.get("type") == "queue-operation":
        return d.get("content") if d.get("operation") == "enqueue" else None
    if d.get("type") != "user" or (d.get("origin") or {}).get("kind") != "human":
        return None
    said = (d.get("message") or {}).get("content")
    return said if isinstance(said, str) else "\n".join(p.get("text") or "" for p in said or [])


def _words(text):
    """The words of each line."""
    return [line.split() for line in text.strip().splitlines()]


def _found(talk, size, text):
    """Whether `text` came into the transcript after its first `size` bytes, within FOUND_S."""
    want, end = _words(text), time.time() + FOUND_S
    while time.time() < end:
        with open(talk, "rb") as f:
            f.seek(size)
            if any(_words(_said(raw) or "") == want for raw in f.read().splitlines()):
                return True
        time.sleep(0.2)
    return False


def _guarded(rec):
    if not away.guarded(rec["pid"]):
        raise No("The Envoy has to be restarted first: it runs without the guard for texts from "
                 "away")


def say(rec, pane, text):
    """Type `text` into the chat of `rec` and return once its transcript has it."""
    talk = chats.transcript(rec.get("sessionId"))
    if talk is None:
        raise No("The Envoy has not said anything yet")
    size, box, guard = talk.stat().st_size, "", None
    if not text.startswith(HOME):
        _guarded(rec)
        guard = [away.note()]
    try:
        # the space at the end closes the list of commands or files that a last word may open
        for piece in pieces(text + " "):
            box = _paste(rec, pane, piece, box)
        _enter(rec, pane, box)
    except No as e:
        if not box and e.code == NOT_NOW:  # nothing was typed yet
            if guard:
                away.undo(*guard)
            raise
        raise No(f"typed on the computer but not sent: {e}", UNSURE) from e
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        raise No("The Envoy went away while the text was typed", UNSURE) from e
    if not _found(talk, size, text):
        raise No("typed, but The Envoy does not show it yet", UNSURE)


def command(args):
    """`mates wall-say`: exit 0, The Envoy has it; 1, not now and nothing was typed; 2, this text
    cannot go; 3, typed but not confirmed, so do not send it again."""
    p = cli._parser("wall-say", "mates wall-say [--home] [--check] < text")
    p.add_argument("--home", action="store_true", help="surely sent over the home network, so it "
                   "counts as typed here; without it, it came from away")
    p.add_argument("--check", action="store_true", help="type nothing: say whether it could go now")
    a = p.parse_args(args)
    if os.environ.get("CLAUDECODE") == "1" and not a.check:
        cli.die("mates wall-say is for the wall's service: what it types counts as Wai's words, so "
                "no chat may run it")
    session.STATE_DIR.parent.mkdir(parents=True, exist_ok=True)
    try:
        text = None if a.check else clean(
            sys.stdin.buffer.read(1 << 16).decode("utf-8", "replace"),
            HOME if a.home else AWAY)
        with open(session.STATE_DIR.parent / "wall-say.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # two texts at once would mix in the box
            rec, pane = ceo()
            if a.check:
                if not a.home:
                    _guarded(rec)
                if look(rec, pane)[0]:
                    raise No("something is typed there")
            else:
                say(rec, pane, text)
    except No as e:
        print(e, file=sys.stderr)
        return e.code
    except (RuntimeError, OSError) as e:
        print(f"The Envoy cannot be reached: {chats._line(str(e), 120)}", file=sys.stderr)
        return NOT_NOW
    return 0
