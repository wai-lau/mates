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
from cli_harness import _env  # noqa: F401  (fixture)

START = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]


class World:
    """A ~/src with projects, their chats' records and transcripts, all in a temp home."""

    def __init__(self, tmp_path):
        self.home = Path(os.environ["HOME"])
        self.src = self.home / "src"
        self.src.mkdir(parents=True)
        (self.home / ".claude" / "sessions").mkdir(parents=True)

    def chat(self, folder, said="Done.", status="idle", since=600, **kw):
        d = self.src / folder
        d.mkdir(parents=True, exist_ok=True)
        rec = {
            "pid": os.getpid(),
            "procStart": START,
            "kind": "interactive",
            "cwd": str(d),
            "sessionId": str(uuid.uuid5(uuid.NAMESPACE_URL, folder)),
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
        sid = str(uuid.uuid5(uuid.NAMESPACE_URL, folder))
        p = session.PROJECTS_DIR / session.repo_key(self.src / folder) / f"{sid}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            for t in texts:
                f.write(
                    json.dumps(
                        {
                            "type": "assistant",
                            "uuid": str(uuid.uuid4()),
                            **kw,
                            "message": {"content": [{"type": "text", "text": t}]},
                        }
                    )
                    + "\n"
                )
        return p

    def at(self, folder, monkeypatch):
        """The commands now come from this folder's chat."""
        sid = str(uuid.uuid5(uuid.NAMESPACE_URL, folder))
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", sid)
        monkeypatch.setenv("CLAUDECODE", "1")
        monkeypatch.setenv("MATES_ROOT", str(self.src / folder))

    def own(self, folder, what="tidy"):
        """This folder's chat has said that it works on something it chose itself."""
        ownwork.save(str(uuid.uuid5(uuid.NAMESPACE_URL, folder)), what)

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
    return World(tmp_path)


def _run(capsys, *args):
    try:
        rc = cli.main(list(args))
    except SystemExit as e:
        rc = e.code
    return rc, *capsys.readouterr()
