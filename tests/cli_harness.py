"""Shared setup for the `mates` command tests: the isolated environment, a real repo with a stub tmux
and qwen, and the Mates harness that drives the CLI against them."""

import datetime
import json
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid

import pytest

import cli
import layout
import session


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(session, "STATE_DIR", tmp_path / "sessions")
    monkeypatch.setattr(session, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # no ~/.claude/private.md
    monkeypatch.delenv("MATES_CLAUDE", raising=False)
    monkeypatch.delenv("MATES_LEAD", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)  # set when pytest runs from a Claude session
    oc = tmp_path / "oc"
    oc.mkdir()
    q = tmp_path / "qwen"
    q.write_text(f"#!/bin/sh\ncase $1 in opencode-dir) echo '{oc}' ;; warm) echo warm >> '{tmp_path}/warm.log' ;; esac\n")
    q.chmod(0o755)
    monkeypatch.setenv("MATES_QWEN", str(q))
    monkeypatch.setattr(cli, "BOX_WAIT_S", 0)  # a screen that shows no box here never will


def _wt(root, n):
    return f"{root}/.claude/worktrees/mates-qwen-{n}"


def _q(root, n, **kw):
    q = {"n": n, "worktree": _wt(root, n), "branch": f"mates/qwen-{n}", "opencode_session": None,
         "closed": False, "task": None}
    q.update(kw)
    return q


def _after(argv, flag):
    return argv[argv.index(flag) + 1]


def _root(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    return str(r)


# --- launch against a stub tmux and a real repo ---------------------------------------

def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _repo(path):
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@t")
    _git(path, "config", "user.name", "t")
    (path / "a.txt").write_text("a\n")
    _git(path, "add", "a.txt")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _stub_tmux(tmp_path, monkeypatch):
    log = tmp_path / "tmux.log"
    p = tmp_path / "tmux"
    p.write_text(f"""#!/bin/sh
printf '%s\\n' "$*" >> '{log}'
case $1 in
  split-window) n=$(cat '{tmp_path}/n' 2>/dev/null || echo 1); echo $((n + 1)) > '{tmp_path}/n'; echo "%$n" ;;
  list-panes) ;;
esac
exit 0
""")
    p.chmod(0o755)
    monkeypatch.setattr(layout, "TMUX", str(p))
    return log


# --- delegation: send, wait, answer, check, diff, sync, merge, discard ---------------------
# A real repo with Qwen worktree 1, a stub tmux whose answers come from files, a stub
# `qwen` whose `exec` records how it was called and runs the command (no sandbox), and an
# OpenCode DB with the session/message/part columns Task 0 recorded.

class Mates:
    def __init__(self, tmp_path, monkeypatch, capsys, private):
        self.t, self.capsys = tmp_path, capsys
        self.private = private  # XDG_STATE_HOME: check snapshots go to <it>/mates/checks
        monkeypatch.setenv("XDG_STATE_HOME", str(private))
        self.root = _repo(tmp_path / "repo")
        self.key = session.repo_key(str(self.root))
        self.oc = tmp_path / "oc"
        self.db = self.oc / "opencode.db"
        con = sqlite3.connect(self.db)
        con.executescript("""
            CREATE TABLE session (id text PRIMARY KEY, project_id text NOT NULL, parent_id text,
                directory text NOT NULL, title text NOT NULL, time_created integer NOT NULL,
                time_updated integer NOT NULL);
            CREATE TABLE message (id text PRIMARY KEY, session_id text NOT NULL,
                time_created integer NOT NULL, time_updated integer NOT NULL, data text NOT NULL);
            CREATE TABLE part (id text PRIMARY KEY, message_id text NOT NULL, session_id text NOT NULL,
                time_created integer NOT NULL, time_updated integer NOT NULL, data text NOT NULL);
        """)
        con.close()
        tm = tmp_path / "tmux"
        tm.write_text(f"""#!/bin/sh
T='{tmp_path}'
printf '%s\\n' "$*" >> "$T/tmux.log"
[ -x "$T/on-any" ] && "$T/on-any"
case $1 in
  list-panes) case "$*" in *window_width*) cat "$T/widths" 2>/dev/null ;; *) cat "$T/panes" 2>/dev/null ;; esac ;;
  split-window) [ -f "$T/noroom" ] && {{ echo "no space for new pane" >&2; exit 1; }}; cat "$T/split-id" ;;
  kill-pane) sed -i "/^$3\t/d" "$T/panes" ;;
  display) case "$*" in *pane_width*) cat "$T/pane-width" 2>/dev/null || echo 80 40 ;;
                        *pane_pid*) cat "$T/pane-pid" 2>/dev/null || echo 0 ;;
                        *) cat "$T/live" 2>/dev/null ;; esac ;;
  capture-pane) cat "$T/capture" 2>/dev/null ;;
  load-buffer) {{ cat; printf '\\n<<END>>\\n'; }} >> "$T/buffers" ;;
  send-keys) [ -x "$T/on-enter" ] && "$T/on-enter" ;;
esac
exit 0
""")
        tm.chmod(0o755)
        monkeypatch.setattr(layout, "TMUX", str(tm))
        q = tmp_path / "qwen-stub"
        q.write_text(f"""#!/bin/sh
case $1 in
  opencode-dir) echo '{self.oc}' ;;
  host) [ -f '{tmp_path}/host' ] || exit 1; cat '{tmp_path}/host' ;;
  exec) shift; [ "$1" = -- ] && shift
        printf '%s|%s|%s|%s|%s|%s\\n' "$PWD" "${{QWEN_ROOT:-}}" "${{QWEN_GIT_RO:-}}" "${{QWEN_RUNTIME:-}}" "${{QWEN_CHECK_DIR:-}}" "$*" >> '{tmp_path}/exec.log'
        cd "${{QWEN_CHECK_DIR:?}}" && exec "$@" ;;
esac
""")
        q.chmod(0o755)
        monkeypatch.setenv("MATES_QWEN", str(q))
        monkeypatch.setenv("MATES_LEAD", "1")
        monkeypatch.setenv("MATES_ROOT", str(self.root))
        monkeypatch.setattr(cli, "LOG", tmp_path / "log.jsonl")
        monkeypatch.setattr(cli, "SESSION_WAIT_S", 0.3)
        monkeypatch.setattr(cli, "SESSION_POLL_S", 0.05)
        monkeypatch.setattr(cli, "WAIT_POLL_S", 0.05)
        self.wt = session.ensure_worktree(self.root, 1)[0]
        st = session.new_state(str(self.root))
        st["qwens"] = [_q(str(self.root), 1)]
        session.save(str(self.root), st)
        self.pane("%1", 1)
        self.live(True)
        self.input("┃  Ask anything… \"Fix a TODO in the codebase\"\n")

    # tmux answers
    def pane(self, pid, n, failed=False):
        with open(self.t / "panes", "a") as f:
            f.write(f"{pid}\t{self.key}:{n}\t{'1' if failed else ''}\n")

    def no_panes(self):
        (self.t / "panes").write_text("")

    def lead_pane(self, pid="%0"):
        with open(self.t / "panes", "a") as f:
            f.write(f"{pid}\t{self.key}:lead\t\n")

    def live(self, on):
        (self.t / "live").write_text("1\n" if on else "\n")

    def input(self, text):
        (self.t / "capture").write_text("some reply\n" * 30 + text)

    def tmux_calls(self):
        p = self.t / "tmux.log"
        return p.read_text().splitlines() if p.exists() else []

    def buffers(self):
        p = self.t / "buffers"
        return p.read_text().split("\n<<END>>\n")[:-1] if p.exists() else []

    # OpenCode DB
    def ses(self, sid, updated_s=None, directory=None):
        con = sqlite3.connect(self.db)
        ms = int((updated_s or time.time()) * 1000)
        con.execute("INSERT INTO session VALUES (?, 'p', NULL, ?, 't', ?, ?)",
                    (sid, str(directory or self.wt), ms, ms))
        con.commit()
        con.close()

    def msg(self, sid, role, created_s, completed_s=None, finish=None, tokens=None, parts=None, **extra):
        """A message row; a user message gets a text part (a lead's brief) unless `parts` says
        otherwise: OpenCode's own user messages have no text or only its continue line."""
        data = {"role": role, "time": {"created": int(created_s * 1000)}, **extra}
        if tokens:
            data["tokens"] = {"input": tokens[0], "output": tokens[1], "reasoning": 0,
                              "cache": {"read": 7, "write": 0}}
        if completed_s is not None:
            data["time"]["completed"] = int(completed_s * 1000)
        if finish:
            data["finish"] = finish
        if parts is None:
            parts = [{"type": "text", "text": "[from Claude] fix a.txt"}] if role == "user" else []
        up = int((completed_s or created_s) * 1000)
        mid = uuid.uuid4().hex
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO message VALUES (?, ?, ?, ?, ?)",
                    (mid, sid, int(created_s * 1000), up, json.dumps(data)))
        for part in parts:
            con.execute("INSERT INTO part VALUES (?, ?, ?, ?, ?, ?)",
                        (uuid.uuid4().hex, mid, sid, int(created_s * 1000), int(created_s * 1000), json.dumps(part)))
        con.commit()
        con.close()

    def on_enter_creates_session(self, sid):
        """OpenCode stand-in: the session row appears when the [from Claude] message is entered."""
        p = self.t / "on-enter"
        p.write_text(f"""#!/usr/bin/env python3
import sqlite3, time
if "[from Claude]" in open('{self.t}/buffers').read():
    con = sqlite3.connect('{self.db}')
    ms = int(time.time() * 1000) + 5000
    con.execute("INSERT OR IGNORE INTO session VALUES ('{sid}', 'p', NULL, '{self.wt}', 't', ?, ?)", (ms, ms))
    con.commit()
""")
        p.chmod(0o755)

    # running commands
    def run(self, *argv):
        self.capsys.readouterr()
        try:
            code = cli.main([str(a) for a in argv])
        except SystemExit as e:
            code = e.code
        out = self.capsys.readouterr()
        return code, out.out, out.err

    def state(self):
        return session.load(str(self.root))

    def task(self, n=1):
        return next(q for q in self.state()["qwens"] if q["n"] == n)["task"]

    def git(self, *args, cwd=None):
        return _git(cwd or self.root, *args)

    def lead_commit(self, name, text):
        (self.root / name).write_text(text)
        self.git("add", name)
        self.git("commit", "-q", "-m", f"lead {name}")
        return self.git("rev-parse", "HEAD")

    def send(self, text="fix a.txt", *extra):
        code, out, err = self.run("send", 1, "--reason", "clear check", "--files", "a.txt", *extra, text)
        assert code == 0, err
        return out, err

    def log(self, started=False):
        """The log rows. A `mates send` logs a qwen "started" row too; they are left out unless `started`."""
        p = self.t / "log.jsonl"
        rows = [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []
        return rows if started else [r for r in rows if not (r["route"] == "qwen" and r["outcome"] == "started")]


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


def _checked_and_diffed(m, edit="b\n"):
    (m.wt / "a.txt").write_text(edit)
    assert m.run("check", 1, "--", "true")[0] == 0
    assert m.run("diff", 1)[0] == 0


ABORT_PY = """import json, sqlite3, sys, time
con = sqlite3.connect(sys.argv[1])
now = int(time.time() * 1000)
for mid, raw in con.execute("SELECT id, data FROM message").fetchall():
    d = json.loads(raw)
    if d.get("role") == "assistant" and not (d.get("time") or {}).get("completed"):
        d.setdefault("time", {})["completed"] = now
        d["error"] = {"name": "MessageAbortedError"}
        con.execute("UPDATE message SET data = ?, time_updated = ? WHERE id = ?", (json.dumps(d), now, mid))
con.commit()
"""


def _escapes(m, arm_after=0.0, armed=False):
    """OpenCode's interrupt, as the tmux stub's send-keys hook. The first Escape arms it: after
    `arm_after` s the footer says "esc again to interrupt". An Escape once it is armed stops the
    reply: the idle footer, and the unfinished reply ends with an abort error in the database.
    One pressed before the armed footer shows is lost: on a real pane a second Escape 0.3 s
    after the first did not take (2026-11-16). `armed`: armed already."""
    t = m.t
    (t / "screen-armed").write_text(_used_screen(EMPTY_BOX, SPIN_AGAIN))
    (t / "screen-idle").write_text(_used_screen(EMPTY_BOX, IDLE_FOOTER))
    (t / "abort.py").write_text(ABORT_PY)
    if armed:
        (t / "armed").touch()
        shutil.copy(t / "screen-armed", t / "capture")
    hook = t / "on-enter"
    hook.write_text(f"""#!/bin/sh
T='{t}'
case "$(tail -1 "$T/tmux.log")" in *Escape) ;; *) exit 0 ;; esac
if [ -f "$T/armed" ]; then
  '{sys.executable}' "$T/abort.py" '{m.db}'
  cp "$T/screen-idle" "$T/capture.new" && mv "$T/capture.new" "$T/capture"
elif [ ! -f "$T/arming" ]; then
  touch "$T/arming"
  (sleep {arm_after}; cp "$T/screen-armed" "$T/capture.new" && mv "$T/capture.new" "$T/capture"; touch "$T/armed") >/dev/null 2>&1 &
fi
exit 0
""")
    hook.chmod(0o755)


def _escape_presses(m):
    return len([c for c in m.tmux_calls() if c == "send-keys -t %1 Escape"])


def _stopped(m):
    return (m.t / "capture").read_text() == (m.t / "screen-idle").read_text()


# --- panes, housekeeping and the log ---------------------------------------------------------

def _lead_window(m, split_id, widths):
    """The lead pane %0 is open; the next split makes `split_id`; `widths` are list-panes rows."""
    m.pane("%0", "lead")
    (m.t / "split-id").write_text(split_id + "\n")
    (m.t / "widths").write_text("".join(f"{w}\n" for w in widths))


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts)) + f".{int(ts * 1000) % 1000:03d}Z"


def _asst(ts, mid, cmd=None, usage=None, tool="Bash"):
    content = [{"type": "tool_use", "id": "tu", "name": tool, "input": {"command": cmd}}] if cmd else \
        [{"type": "text", "text": "thinking about it"}]
    return {"type": "assistant", "timestamp": _iso(ts), "uuid": uuid.uuid4().hex,
            "message": {"id": mid, "role": "assistant", "content": content, "usage": usage or {}}}


def _usage(i, cc, o, cr):
    return {"input_tokens": i, "cache_creation_input_tokens": cc, "output_tokens": o, "cache_read_input_tokens": cr}


# --- mates runtime: the lead installs what Qwen needs (owner rule, 2026-11-11: allow the leader to install
# things, the sandboxed-install option). Builds the committed .mates/runtime.sh and
# restarts the idle Qwen panes on it, each with its OpenCode chat kept.

RT_SCRIPT = '# lockfiles: a.txt\nmkdir -p "$MATES_RUNTIME/bin"; echo "PATH=$MATES_RUNTIME/bin" > "$MATES_RUNTIME/env"\n'


def _rt_commit(m, script=RT_SCRIPT):
    (m.root / ".mates").mkdir(exist_ok=True)
    (m.root / ".mates/runtime.sh").write_text(script)
    m.git("add", "-f", ".mates/runtime.sh")  # .mates/ is in info/exclude (Qwen's protocol files)
    m.git("commit", "-q", "-m", "runtime")


# --- the pane's screen in a used OpenCode session (once, send/answer refused a used
# pane; `mates wait` read idle mid-task). Shapes copied from real 59-63 column panes.

IDLE_FOOTER = ["   /home/u/src/x/.claude/     37.9K (5 ctrl+p",
               "   worktrees/mates-qwen-1                          commands"]


SPIN_FOOTER = ["   ⬝⬝⬝⬝■■■■  esc interrupt       35.3K (54%)  ctrl+p commands"]


# after one Escape: the interrupt is armed and the reply goes on
SPIN_AGAIN = ["   ⬝⬝⬝⬝■■■■  esc again to interrupt   35.3K (54%)  ctrl+p commands"]


EMPTY_BOX = ["  ┃", "  ┃", "  ┃"]


def _used_screen(box_rows, footer):
    """A used session: no placeholder anywhere. Past user messages in the chat above
    share the ┃ gutter with the input box."""
    chat = ["     Done. All tests pass (3/3, 24/24, 12/12).", "",
            "     ▣  Build · qwen3.8-27b-turbo · 27m 55s", "",
            "  ┃", "  ┃  fix the clock", "  ┃", "",
            "     + Thought: 2.1s", "", "     Fixed.", "",
            "     ▣  Build · qwen3.8-27b-turbo · 40s", ""]
    box = [*box_rows, "  ┃  Build · qwen3.8-27b-turbo local", "  ╹" + "▀" * 56]
    return "\n".join([*["     earlier reply"] * 20, *chat, *box, *footer]) + "\n"


# --- the retro reads the Qwen chats (owner rule, 2026-11-12: the audit log must have the lead messages,
# and show both Claude's, Qwen's and hers).
# Source: each repo's OpenCode database (session.opencode_db(repo)), top-level sessions in
# that repo's Qwen worktrees, messages created that UTC day. Each goes in as one JSON line
# with "from": "lead" (a user message starting "[from Claude]"), "other" (any other user
# message: Wai typing, or a lead pasting by hand) or "qwen" (an assistant message: its text
# parts and the tool calls it made, never tool output or reasoning).

def _chat_db(rt, monkeypatch):
    db = rt.t / "oc" / "opencode.db"
    if not db.exists():
        db.parent.mkdir(exist_ok=True)
        con = sqlite3.connect(db)
        con.executescript("""
            CREATE TABLE session (id text PRIMARY KEY, project_id text NOT NULL, parent_id text,
                directory text NOT NULL, title text NOT NULL, time_created integer NOT NULL,
                time_updated integer NOT NULL);
            CREATE TABLE message (id text PRIMARY KEY, session_id text NOT NULL,
                time_created integer NOT NULL, time_updated integer NOT NULL, data text NOT NULL);
            CREATE TABLE part (id text PRIMARY KEY, message_id text NOT NULL, session_id text NOT NULL,
                time_created integer NOT NULL, time_updated integer NOT NULL, data text NOT NULL);
        """)
        con.close()
    monkeypatch.setattr(session, "opencode_db", lambda root: db)
    return db


def _chat_msg(db, when, text=None, repo="/home/x/src/widget", n=1, role="user", parent=None, parts=None):
    """One message; `parts` is a list of OpenCode part dicts (default: one text part).
    `when` is an ISO UTC time like 2026-11-09T12:00:00."""
    ms = int(datetime.datetime.fromisoformat(when).replace(tzinfo=datetime.UTC).timestamp() * 1000)
    sid = f"ses_{repo.strip('/').replace('/', '_')}_{n}_{parent or 'top'}"
    con = sqlite3.connect(db)
    con.execute("INSERT OR IGNORE INTO session VALUES (?, 'p', ?, ?, 't', ?, ?)",
                (sid, parent, f"{repo}/.claude/worktrees/mates-qwen-{n}", ms, ms))
    mid = uuid.uuid4().hex
    con.execute("INSERT INTO message VALUES (?, ?, ?, ?, ?)",
                (mid, sid, ms, ms, json.dumps({"role": role, "time": {"created": ms}})))
    for i, p in enumerate(parts or [{"type": "text", "text": text}]):
        con.execute("INSERT INTO part VALUES (?, ?, ?, ?, ?, ?)",
                    (uuid.uuid4().hex, mid, sid, ms + i, ms + i, json.dumps(p)))
    con.commit()
    con.close()


# --- close unused Qwen panes (owner rules, 2026-11-12: close unused opencode panes after 30m;
# 2026-11-27: close them more aggressively to save resources, now 10m) ---
# An unused pane: no open task, OpenCode not replying, nothing typed in its input box, and
# no use for IDLE_CLOSE_S (the later of the task's end, the pane's start, and its newest
# OpenCode message, which also counts Wai chatting with Qwen directly). `mates reap` closes
# such panes as `mates remove` does, minus the worktree removal; `mates add` reopens one.

def _idle_since(m, s_ago, n=1):
    st = m.state()
    next(q for q in st["qwens"] if q["n"] == n)["idle_since"] = time.time() - s_ago
    session.save(str(m.root), st)


def _old_chat(m, s_ago, sid="ses_old"):
    t = time.time() - s_ago
    m.ses(sid, updated_s=t)
    m.msg(sid, "assistant", t - 5, t, finish="stop")


def _reap(m):
    code, out, err = m.run("reap")
    assert code == 0, err
    return out


# --- send checks the pane, then acts minutes later: what it checked first holds again before it
# resets the worktree and pastes.

def _during_base_check(m, monkeypatch, what, code=1):
    def run_check(*a, **k):
        what()
        return code, "red"
    monkeypatch.setattr(cli, "run_check", run_check)


def _lead_transcript(m, rows):
    d = session.PROJECTS_DIR / m.key
    d.mkdir(parents=True, exist_ok=True)
    (d / "lead-sid.jsonl").write_text("".join(json.dumps(x) + "\n" for x in
                                              [{"type": "custom-title", "customTitle": "mates repo"}, *rows]))


# Helpers the moved retro tests (test_retro_cmd.py, test_retro_messages.py) share with the tests here.

def _capture(m, text):
    (m.t / "capture").write_text(text)


def _send_check(m, cmd, text="fix a.txt"):
    return m.run("send", 1, "--reason", "clear check", "--files", "a.txt", "--check", cmd, text)
