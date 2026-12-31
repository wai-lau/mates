"""Close the tmux tab of a project's chat that nobody has used for some hours (owner rule,
2026-12-30: 2 hours). The chat ends as with its own /exit, so nothing is lost: `mates open <folder>`
brings the same conversation back. `mates autoclose` switches it on or off and says of each chat
why it stays open; with `mates stay` a chat asks to be left open until a given time.

It never closes The Envoy's chat, which nobody could open again, or a private folder's, whose
transcript mates does not read and so cannot know its timers. Any doubt keeps a chat open."""
import contextlib
import datetime
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import chats
import cli
import jobs
import layout
import leadwake
import session
import shrink
import subagents

HOURS = 2          # when it is switched on without a number
STAY_MAX_H = 72    # a chat may ask to stay open for at most this long
LOOK_S = 60        # how often the chats are looked at
AGAIN_S = 6 * 3600  # a chat that did not end when asked is left alone for this long
SHRUNK_S = 15 * 60  # a turn this soon after mates' own /compact was that one, no use of the chat
EXIT_S = 60        # how long a chat may take to end
SHELLS = {"zsh", "bash", "sh"}


def _file(name):
    return session.STATE_DIR.parent / name


def _change(name, fn):
    """Read, change and save one of the two small files, under one lock."""
    _file("").mkdir(parents=True, exist_ok=True)
    with session._locked("autoclose", session.fcntl.LOCK_EX):
        data = chats._read_json(_file(name))
        fn(data)
        tmp = _file(f".{name}.{os.getpid()}")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, _file(name))


def hours():
    """After how many idle hours a chat is closed, or None while this is switched off."""
    try:
        h = float((Path.home() / ".config" / "mates" / "autoclose").read_text())
    except (OSError, ValueError):
        return None
    return h if h > 0 else None


def closed():
    """{folder: {"session", "name", "at", "tmux", "pane", "shell"}} of the chats closed here and not
    opened since."""
    return {f: r for f, r in chats._read_json(_file("autoclosed.json")).items() if r.get("session")}


def forget(folder):
    """The chat of this folder is open again."""
    if str(folder) in chats._read_json(_file("autoclosed.json")):
        _change("autoclosed.json", lambda d: d.pop(str(folder), None))


def reopened(root):
    """The conversation that a start in this folder has to bring back, or None: the one closed here.
    Asked once per start."""
    sid = (closed().get(str(root)) or {}).get("session")
    forget(root)
    return sid if chats.transcript(sid) else None


def last_used(rec):
    """When the chat last did something (epoch): its last turn, or a command the owner ran in it.
    The /compact that mates types into an idle chat does not count."""
    at = rec["statusUpdatedAt"] / 1000
    with contextlib.suppress(OSError):
        for line in reversed((cli.LOG.parent / "shrunk.jsonl").read_text().splitlines()[-200:]):
            row = json.loads(line)
            if row["session"] == rec["sessionId"]:
                if -60 <= at - row["ts"] < SHRUNK_S:
                    at = row["ts"] - shrink.IDLE_S
                break
    ran = chats.last_local(rec["sessionId"])
    return max(at, ran[2]) if ran else at


def timers(sid):
    """When each timer that the chat has set in itself goes off for the last time (epoch). They live
    in its process alone. (Its other alarm, a wake-up, is at most an hour ahead: an idle chat has
    none.)"""
    live = {}
    path = chats.transcript(sid)
    with open(path, "rb") as f:
        for raw in f:
            if b'"nextFireAt"' not in raw and b'"CronDelete"' not in raw:
                continue
            with contextlib.suppress(ValueError, KeyError, TypeError, AttributeError):
                d = json.loads(raw)
                made = d.get("toolUseResult")
                if isinstance(made, dict) and "id" in made and "nextFireAt" in made:
                    ends = made["nextFireAt"] + (made["maxAgeMs"] if made["recurring"] else 0)
                    live[made["id"]] = ends / 1000
                    continue
                for p in d["message"]["content"]:
                    if p.get("name") == "CronDelete":
                        live.pop(p["input"]["id"], None)
    return list(live.values())


def _at_work(rec):
    """Whether a job that this chat started runs: a shell of its own, or a process it left behind
    that uses the processor."""
    procs, chat = jobs._procs(), rec["pid"]
    up = float((jobs.loadguard.PROC / "uptime").read_text().split()[0])
    mine = f"CLAUDE_CODE_SESSION_ID={rec['sessionId']}".encode()
    for p, (_, _, start, cpu) in procs.items():
        if p == chat:
            continue
        if chat in jobs._above(p, procs):
            if jobs.SNAPSHOT in jobs._read(p, "cmdline"):
                return True
        elif cpu > jobs.WORK * (up - start) and mine in jobs._read(p, "environ").split(b"\0"):
            return True
    return False


def _pane_why(pane):
    """Why the chat in this pane may not be closed, as far as its tab shows, else None."""
    window = cli._tmux_out("display-message", "-p", "-t", pane, "#{window_id}").strip()
    if window in cli._tmux_out("list-clients", "-F", "#{window_id}").split():
        return "its tab is the one on screen"
    if cli._tmux_out("display-message", "-p", "-t", pane, "#{pane_in_mode}").strip() != "0":
        return "its tab is scrolled back"
    screen = cli._tmux_out("capture-pane", "-e", "-p", "-t", pane)
    if not leadwake.idle_and_empty(leadwake.plain(screen)):
        return "there is text in its input box, or a question on its screen"
    return None


def why_open(rec, recs, after, now, mem=None):
    """Why this chat stays open, in words, or None when it may be closed: the cheap looks first.
    `recs` are all running chats, `after` the idle hours, `mem` the watcher's memory."""
    folder, sid, mem = rec["cwd"], rec.get("sessionId"), {} if mem is None else mem
    if rec.get("status") != "idle":
        return {"busy": "it is working", "shell": "a background job of it is running",
                "waiting": "it asks something in its tab"}.get(rec.get("status"), "state unknown")
    if not isinstance(rec.get("statusUpdatedAt"), (int, float)):
        return "state unknown"
    if now - rec["statusUpdatedAt"] / 1000 < after * 3600 - shrink.IDLE_S - SHRUNK_S:
        return f"used {chats._ago(now - rec['statusUpdatedAt'] / 1000)} ago"
    if chats.private(folder):
        return "private folder: mates cannot see whether it has a timer"
    if now - (used := last_used(rec)) < after * 3600:
        return f"used {chats._ago(now - used)} ago"
    stay = chats._read_json(_file("stay.json")).get(folder) or {}
    if stay.get("until", 0) > now:
        until = time.strftime("%m-%d %H:%M", time.localtime(stay["until"]))
        return f"asked to stay until {until}: {chats._line(stay['why'], 120)}"
    if not (Path(folder) / ".git").exists() or "/.claude/worktrees/" in f"{folder}/" \
            or chats.transcript(sid) is None or sum(r["cwd"] == folder for r in recs) > 1:
        return "mates open could not bring this very conversation back"
    if any(not q.get("closed") for q in chats._read_json(
            session.STATE_DIR / f"{session.repo_key(folder)}.json").get("qwens", [])):
        return "a Qwen pane of it is open"
    if any(key == session.repo_key(folder) for key, _ in subagents.running(now)):
        return "a follower of it is at work"
    size = chats.transcript(sid).stat().st_size  # it can be hundreds of MB: read once
    if mem.get(("timers", sid), (None,))[0] != size:
        mem["timers", sid] = (size, timers(sid))
    if any(end > now for end in mem["timers", sid][1]):
        return "it has a timer that has yet to go off"
    if _at_work(rec):
        return "a job that it started is running"
    pane = shrink.pane_of(rec)
    return _pane_why(pane) if pane else "it is in no tab of this tmux"


def tick(mem, now):
    """Close the chats that are due, looking at most once a minute. `mem` is the watcher's memory.
    Returns the names."""
    after = hours()
    if after is None or now - mem.get("at", 0) < LOOK_S:
        return []
    mem["at"], done, recs = now, [], chats.live()
    was = chats._read_json(_file("autoclosed.json"))
    for rec in recs:
        old = was.get(rec["cwd"]) or {}
        if old.get("session") and old["pid"] != rec["pid"]:  # started again, but not by mates
            forget(rec["cwd"])
        if now - old.get("failed", 0) < AGAIN_S:
            continue
        with contextlib.suppress(RuntimeError, OSError, ValueError, KeyError):
            if why_open(rec, recs, after, now, mem) is None and _close(rec, now):
                done.append(rec.get("name") or os.path.basename(rec["cwd"]))
    return done


def _close(rec, now):
    """Type /exit into the chat, and leave the rest to a process of its own: the watcher that runs
    this may end with that very tab. The record comes first, so that no look finds the chat gone
    without a reason."""
    pane, folder = shrink.pane_of(rec), rec["cwd"]
    if pane is None:
        return False
    shell, tab = cli._tmux_out("display-message", "-p", "-t", pane,
                               "#{pane_pid} #{session_name}").strip().split(" ", 1)
    row = {"session": rec["sessionId"], "name": rec.get("name"), "at": now, "tmux": tab,
           "pane": pane, "shell": int(shell), "pid": rec["pid"], "procStart": rec["procStart"]}
    _change("autoclosed.json", lambda d: d.update({folder: row}))
    if not leadwake.type_into(pane, "/exit"):
        forget(folder)
        return False
    _finisher(folder)
    return True


def _finisher(folder):
    subprocess.Popen([sys.executable, str(cli.HERE / "cli.py"), "autoclose", "--finish", folder],
                     cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def _wait(done, seconds):
    end = time.time() + seconds
    while not (ok := done()) and time.time() < end:
        time.sleep(0.5)
    return ok


def finish(folder):
    """After /exit: wait for the chat to end, then close the shell it leaves in its tab, if that
    runs nothing. tmux's layout is saved each minute while somebody is attached to it; with nobody
    there it is saved here, so that a restart of the computer does not bring the tab
    back. A chat that did not end stays, and is not asked again for AGAIN_S."""
    row = closed().get(folder) or cli.die(f"{folder} is not being closed")
    if not _wait(lambda: not chats._alive(row), EXIT_S):
        cli._tmux_out("send-keys", "-t", row["pane"], "Escape")  # a question whether to end
        _change("autoclosed.json", lambda d: d.update({folder: {"failed": time.time()}}))
        return 1

    def shell_only():
        try:
            pid, name = cli._tmux_out("display-message", "-p", "-t", row["pane"],
                                      "#{pane_pid} #{pane_current_command}").split()
        except (RuntimeError, ValueError):
            return "gone"
        idle = int(pid) == row["shell"] and name in SHELLS \
            and not any(up == int(pid) for up, *_ in jobs._procs().values())
        return "shell" if idle else None
    if _wait(shell_only, 15) == "shell":
        cli._tmux_out("kill-pane", "-t", row["pane"])
    with open(cli.LOG.parent / "autoclosed.jsonl", "a") as f:
        f.write(json.dumps({"ts": int(row["at"]), "folder": folder, "session": row["session"]})
                + "\n")
    save = layout._tmux("show-option", "-gqv", "@resurrect-save-script-path").stdout.strip()
    if os.access(save or "/nowhere", os.X_OK) and not layout._tmux("list-clients").stdout.strip():
        layout._tmux("run-shell", "-b", f"{save} quiet")
    return 0


def _until(a, now):
    """The end that `mates stay` was given (epoch)."""
    if a.hours is not None:
        end = now + a.hours * 3600
    else:
        day = datetime.datetime.fromtimestamp(now)
        for form in ("%H:%M", "%Y-%m-%d %H:%M"):
            with contextlib.suppress(ValueError):
                at = datetime.datetime.strptime(a.until, form)
                if form == "%H:%M":
                    at = day.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
                    at += datetime.timedelta(days=at <= day)
                end = at.timestamp()
                break
        else:
            cli.die("--until takes 14:30 or '2027-01-02 14:30'")
    if not now < end <= now + STAY_MAX_H * 3600:
        cli.die(f"the end must be within the next {STAY_MAX_H} hours: ask again when it comes")
    return end


def stay(args):
    """`mates stay`: this chat, or for The Envoy that of a folder, is not closed until a time."""
    p = cli._parser("stay", 'mates stay [FOLDER] (--until HH:MM | --hours N) "<why>" | --done')
    p.add_argument("words", nargs="*", metavar="[FOLDER] WHY")
    end = p.add_mutually_exclusive_group(required=True)
    end.add_argument("--until")
    end.add_argument("--hours", type=float)
    end.add_argument("--done", action="store_true")
    a = p.parse_intermixed_args(args)
    words, need = a.words, 0 if a.done else 1
    if len(words) == need + 1:
        folder, words = str(chats._resolve(words[0])), words[1:]
    else:
        sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
        folder = next((r["cwd"] for r in chats.live() if r.get("sessionId") == sid), None) \
            or cli.die("name the folder: this is no project's chat")
    if len(words) != need or not all(x.strip() for x in words):
        cli.die('say why, in one argument: mates stay --until 14:30 "<why>"')
    if a.done:
        _change("stay.json", lambda d: d.pop(folder, None))
        print(f"mates: {folder} may close again when it is idle")
        return 0
    now = time.time()
    until = _until(a, now)
    _change("stay.json", lambda d: d.update({folder: {"until": until, "why": words[0]}}))
    print(f"mates: {folder} stays open until "
          f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(until))}")
    return 0


def command(args):
    """`mates autoclose`: what is closed, what stays open and why; `on` and `off`."""
    p = cli._parser("autoclose", "mates autoclose [on [--hours N] | off]")
    p.add_argument("switch", nargs="?", choices=("on", "off"))
    p.add_argument("--hours", type=float, default=HOURS)
    p.add_argument("--finish", metavar="FOLDER", help="mates' own: after a chat was told to end")
    a = p.parse_args(args)
    if a.finish:
        return finish(a.finish)
    if a.switch:
        if not 0.5 <= a.hours <= 168:
            cli.die("--hours is between 0.5 and 168")
        conf = Path.home() / ".config" / "mates" / "autoclose"
        conf.parent.mkdir(parents=True, exist_ok=True)
        conf.write_text(f"{a.hours:g}\n" if a.switch == "on" else "off\n")
    after, now, recs = hours(), time.time(), chats.live()
    print(f"On: a chat unused for {after:g} hours is closed (mates autoclose off)" if after else
          "Off: no chat is closed by itself (mates autoclose on)")
    for r in recs:
        why = why_open(r, recs, after or HOURS, now)
        print(f"  {chats._line(str(r.get('name')), 60)}: "
              + (f"stays open, {why}" if why else "may be closed now"))
    for folder, row in closed().items():
        at = time.strftime("%m-%d %H:%M", time.localtime(row["at"]))
        print(f"  {chats._line(str(row['name']), 60)}: closed {at}, back with mates open "
              f"{Path(folder).name}")
    return 0
