"""Shared setup for the CEO's tests: a ~/src with projects, their chats' records and transcripts."""

import json
import os
import time
import uuid
from pathlib import Path

import pytest

import cli
import ownwork
import session
import usage
from cli_harness import _env  # noqa: F401  (fixture)

START = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]


def stamp(at):
    """An epoch as a transcript has it."""
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(at))


class World:
    """A ~/src with projects, their chats' records and transcripts, all in a temp home."""

    def __init__(self, tmp_path):
        self.home = Path(os.environ["HOME"])
        self.src = self.home / "src"
        self.src.mkdir(parents=True)
        (self.home / ".claude" / "sessions").mkdir(parents=True)
        self.usage()

    def chat(self, folder, said="Done.", status="idle", since=600, **kw):
        d = self.src / folder
        d.mkdir(parents=True, exist_ok=True)
        rec = {
            "pid": os.getpid(),
            "procStart": START,
            "kind": "interactive",
            "cwd": str(d),
            "sessionId": self.sid(folder),
            "name": Path(folder).name,
            "status": status,
            "statusUpdatedAt": int((time.time() - since) * 1000),
            **kw,
        }
        (self.home / ".claude" / "sessions" / f"{Path(folder).name}.json").write_text(
            json.dumps(rec)
        )
        if said:
            self.say(folder, said)
        return rec

    def say(self, folder, *texts, **kw):
        sid = self.sid(folder)
        p = session.PROJECTS_DIR / session.repo_key(self.src / folder) / f"{sid}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            for t in texts:
                f.write(
                    json.dumps(
                        {
                            "type": "assistant",
                            "uuid": str(uuid.uuid4()),
                            "timestamp": stamp(time.time()),
                            **kw,
                            "message": {"content": [{"type": "text", "text": t}]},
                        }
                    )
                    + "\n"
                )
        return p

    @staticmethod
    def sid(folder):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, folder))

    def at(self, folder, monkeypatch):
        """The commands now come from this folder's chat."""
        sid = self.sid(folder)
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", sid)
        monkeypatch.setenv("CLAUDECODE", "1")
        monkeypatch.setenv("MATES_ROOT", str(self.src / folder))

    def own(self, folder, what="tidy", kind="", event=""):
        """This folder's chat has said that it works on something it chose itself."""
        sid = self.sid(folder)
        ownwork.save(sid, what, str(self.src / folder), kind, event)

    def usage(self, used=45.0, five=3.0, days=4):
        """What the statusline saved of the week's usage, `days` into the week: the pace line is
        then at 54%."""
        reset = time.time() + (7 - days) * 86400
        at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(reset))
        p = self.home / ".claude" / "cache" / "statusline_usage.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        week = {"utilization": used, "resets_at": at}
        p.write_text(json.dumps({"usage": {"seven_day": week,
                                           "five_hour": {"utilization": five}}}))

    def plan(self, ladder=(), pie=(), asked=()):
        """What Wai saved: `app:bugs` on the ladder, ("app:docs", 3) in the pie."""
        def cut(word):
            folder, _, kind = word.partition(":")
            return f"{self.src / folder}\t{kind}"
        self.config("priorities", "\n".join([
            *(f"ladder\t{cut(x)}" for x in ladder), *(f"pie\t{cut(x)}\t{n}" for x, n in pie),
            *(f"asked\t{self.src / x}" for x in asked)]))

    def end(self, folder):
        (self.home / ".claude" / "sessions" / f"{Path(folder).name}.json").unlink()

    def doc(self, folder, text):
        (self.src / folder).mkdir(parents=True, exist_ok=True)
        (self.src / folder / "OPEN-QUESTIONS.md").write_text(text)

    def config(self, name, text):
        d = self.home / ".config" / "mates"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text)


@pytest.fixture
def w(tmp_path, monkeypatch):
    for k in ("MATES_ROOT", "MATES_CEO", "MATES_SRC", "CLAUDECODE", "TMUX_PANE", "MATES_RELAUNCH",
              "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(k, raising=False)
    world = World(tmp_path)
    cache = world.home / ".claude" / "cache" / "statusline_usage.json"
    monkeypatch.setattr(usage, "cache_path", lambda: cache)
    return world


def _run(capsys, *args):
    try:
        rc = cli.main(list(args))
    except SystemExit as e:
        rc = e.code
    return rc, *capsys.readouterr()
