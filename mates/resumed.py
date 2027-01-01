"""After a start of the computer, help the chats that tmux brought back past the one dialog that
would hold them until somebody presses a key: Claude Code asks how to resume a conversation that is
old and big. ~/bin/tmux-claude-panes starts this once it has typed the chats' commands. With nobody
at the keyboard, The Envoy's own chat would stand there too, and then nothing would go on."""
import time

import chats
import cli

LOOK_S = 300  # the chats of a whole restore come up within this; each loads its conversation
AGAIN_S = 2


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
    return 0
