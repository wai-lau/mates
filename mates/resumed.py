"""After a start of the computer, help the chats that tmux brought back past the one dialog that
would hold them until somebody presses a key: Claude Code asks how to resume a conversation that is
old and big. ~/bin/tmux-claude-panes starts this once it has typed the chats' commands. With nobody
at the keyboard, The Envoy's own chat would stand there too, and then nothing would go on. Its first
message comes with its start (ceo.py); should the question swallow it, it is typed here."""
import datetime
import json
import time

import ceo
import chats
import cli
import leadwake

LOOK_S = 300  # the chats of a whole restore come up within this; each loads its conversation
AGAIN_S = 2


def _answered_since(rec, since):
    """Whether the chat has replied since `since` (epoch s)."""
    for line in chats._end(rec.get("sessionId")):
        try:
            row = json.loads(line)
            if row.get("type") == "assistant" and datetime.datetime.fromisoformat(
                    row["timestamp"]).timestamp() > since:
                return True
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # the cut first line, or a row of another kind
    return False


def _start_the_envoy():
    """Type ceo.BOOT into The Envoy's chat when it has said nothing since the computer started and
    is idle with an empty box. What to print, or None."""
    rec = next((r for r in chats.running() if r["cwd"] == str(chats.src())), None)
    up = ceo.up_s()
    if rec is None or up > ceo.BOOT_S or _answered_since(rec, time.time() - up):
        return None
    if leadwake.wake(chats.src(), ceo.BOOT):
        return "The Envoy had no first message: typed it"
    return "The Envoy has said nothing yet, and its chat is busy or not at an empty box"


def command(args):
    cli._parser("resumed", "mates resumed").parse_args(args)
    helped, end = {}, time.time() + LOOK_S
    while time.time() < end:
        for rec in chats.running():
            # Once a chat: a dialog that is still there, or comes back, is for the owner.
            if rec["pid"] not in helped and rec.get("status") == "waiting" \
                    and chats._take_summary(rec):
                helped[rec["pid"]] = rec["cwd"]
                print(f"{time.strftime('%F %T')} {rec['cwd']}: resumed from its summary",
                      flush=True)
        time.sleep(AGAIN_S)
    print(f"{time.strftime('%F %T')} {len(helped)} of {len(chats.running())} chats stood at the "
          "question how to resume")
    if line := _start_the_envoy():
        print(f"{time.strftime('%F %T')} {line}")
    return 0
