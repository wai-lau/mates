"""Reviews the owner lets go past the followers' pace line (owner rule, 2027-01-02).

`mates over-line` saves one allowance: one repo's chat may start Claude followers that review the
pull requests of one project, up to a number at once, until a set time. It takes her words, which
must be found in what she typed. They stop BELOW the line of her own prompts, and the 5-hour window
holds them back like any follower. Nothing else changes: that chat's other followers, the other
chats and the pie keep to the line."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import cli
import usage

SAID = Path.home() / ".claude" / "wai_said.py"
MOST = usage.MAX_FOLLOWERS
BELOW = 3.0  # % of the week kept under the line of her own prompts, so reviews never block those
DAYS = 7  # an allowance ends within the usage week it was given in, or soon after
WHEN = "%Y-%m-%d %H:%M"


def _path():
    return Path(cli.LOG).parent / "over-line.json"


def allowed(now=None):
    """{"repo", "of", "most", "until", "words"}, or None when there is none or it has ended."""
    try:
        st = json.loads(_path().read_text())
        st = {"repo": str(st["repo"]), "of": str(st["of"]), "most": int(st["most"]),
              "until": float(st["until"]), "words": str(st["words"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return st if st["until"] > (time.time() if now is None else now) else None


def _until(st):
    return time.strftime("%b %-d %H:%M", time.localtime(st["until"]))


def split(rows):
    """(the open follower rows that hold a slot of the switch, those of reviews over the line)."""
    return [r for r in rows if not r.get("over_line")], [r for r in rows if r.get("over_line")]


def seats(h, over, root):
    """Put the reviews into `h` (panes.follower_slots): `reviews` says how many may start now and
    why none, for repo `root` when the allowance is its own. Reviews over the line (`over`, their
    open rows) hold no slot of the switch, but the 5-hour window counts every follower."""
    running = sum(map(len, h["open"].values())) + len(over)
    window = h.get("window", usage.NO_LIMIT)
    if over and window < usage.NO_LIMIT and h.get("followers"):
        h["followers"] = max(0, min(h["followers"], window - running))
    st = allowed()
    if st is None:
        return h
    theirs = [r for r in over if r.get("repo") == st["repo"]]
    here = len(theirs) + len(h["open"].get(Path(st["repo"]).name, []))
    free, why = st["most"] - here, f"{here} followers of this chat are open"
    if "why" in h:
        free, why = 0, h["why"]
    elif h.get("used", 0) >= (stop := h.get("prompt_line", usage.TOP) - BELOW):
        free, why = 0, (f"7-day usage {h['used']:.1f}%, and reviews stop at {stop:.1f}%, "
                        f"{BELOW:.0f}% under the line of Wai's own prompts")
    elif window < usage.NO_LIMIT and window - running < free:
        free, why = window - running, (f"5-hour usage {h['five_hour']:.0f}% allows {window} "
                                       f"followers at once, and {running} are open in every repo")
    h["reviews"] = dict(st, mine=root == st["repo"], free=max(0, free), why=why,
                        ids=[r.get("task_id") or "?" for r in theirs])
    return h


def says(h):
    """What `mates followers` says of it: how to start one in the chat it is for, and elsewhere
    that it is no fault."""
    r = h.get("reviews")
    if not r:
        return ""
    ids = f"; over the line now: {', '.join(r['ids'])}" if r["ids"] else ""
    if not r["mine"]:
        return (f" Reviews of {r['of']} by the {Path(r['repo']).name} chat may go over the pace "
                f"line until {_until(r)}, as Wai allowed{ids}; this changes nothing here.")
    may = f"{r['free']} more may start now" if r["free"] else f"none more may start now: {r['why']}"
    return (f"Reviews of {r['of']} may go over the followers' pace line until {_until(r)}, as Wai "
            f"allowed, but stop {BELOW:.0f}% under the line of her own prompts: {may} (up to "
            f"{r['most']} followers of this chat at once{ids}). Start each with "
            f"`mates log-route claude-subagent ... --outcome started --model M --review "
            f"{r['of']}#<number>`. Every other follower goes by the rest of this line. ")


def start(a, slots):
    """For a follower start with `--review`: True when it goes over the line, False when the switch
    decides, as no allowance covers it. Ends the command when the allowance has no room."""
    r = slots.get("reviews")
    if not a.review:
        return False
    m = re.fullmatch(r"([\w.-]+)#(\d+)", a.review)
    if not m:
        cli.die("--review takes the pull request as NAME#NUMBER; nothing logged")
    if not r or not r["mine"] or m[1].lower() != r["of"].lower():
        return False
    if not r["free"]:
        cli.die(f"no review may start now ({r['why']}); nothing logged", 1)
    return True


def _found(words):
    """Whether she typed `words` herself, at home: exit 3 is the wall away from home."""
    r = subprocess.run([sys.executable, "-I", str(SAID), words], capture_output=True, text=True)
    return r.returncode == 0


def command(args):
    """mates over-line: show, save or end the allowance."""
    p = cli._parser("over-line", "mates over-line [--end | --repo DIR --of PROJECT --until "
                    "'YYYY-MM-DD HH:MM' --words \"<Wai's words>\" [--most N]]")
    p.add_argument("--end", action="store_true", help="end it now")
    p.add_argument("--repo", help="the folder of the chat that may start the reviews")
    p.add_argument("--of", help="the project whose pull requests they review")
    p.add_argument("--until", help="when it ends by itself")
    p.add_argument("--most", type=int, default=MOST, help="followers of that chat at once")
    p.add_argument("--words", help="what Wai typed to allow it, word for word")
    a = p.parse_args(args)
    if a.end:
        _path().unlink(missing_ok=True)
        print("mates: no review may go over the pace line any more; those at work finish")
        return 0
    if any((a.repo, a.of, a.until, a.words)):
        _save(a)
    st = allowed()
    print(f"mates: the {Path(st['repo']).name} chat may run up to {st['most']} followers at once "
          f"that review {st['of']}, past the pace line, until {_until(st)}. `mates over-line "
          "--end` ends it" if st else "mates: no review may go over the pace line")
    return 0


def _save(a):
    if not all((a.repo, a.of, a.until, a.words)):
        cli.die("it takes --repo, --of, --until and --words together")
    repo = Path(a.repo).expanduser().resolve()
    if not (repo / ".git").exists():
        cli.die(f"{repo} is no git repo")
    if not re.fullmatch(r"[\w.-]+", a.of):
        cli.die("--of takes the project's bare name, as in NAME#123")
    try:
        until = time.mktime(time.strptime(a.until, WHEN))
    except ValueError:
        cli.die("--until takes 'YYYY-MM-DD HH:MM'")
    if not 0 < until - time.time() <= DAYS * 86400:
        cli.die(f"--until must be in the next {DAYS} days")
    if not 1 <= a.most <= MOST:
        cli.die(f"--most is 1 to {MOST}")
    if not _found(a.words):
        cli.die("Wai did not type these words at home, so nothing was saved (wai_said.py)")
    tmp = _path().with_suffix(f".{os.getpid()}")
    tmp.write_text(json.dumps({"repo": str(repo), "of": a.of, "most": a.most, "until": until,
                               "words": a.words}))
    os.replace(tmp, _path())
