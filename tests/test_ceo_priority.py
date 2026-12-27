"""Who uses what of the Claude usage and the CPU, as `mates priority` shows it. Who goes first, and
who may set it, is in test_pie.py."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import os
import subprocess
import time

import cli  # noqa: F401  (first: the command modules import it back)
import panes
import priority
import session
import usage
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)


def _slots(monkeypatch, root, maximum, rows=()):
    monkeypatch.setattr(
        panes,
        "_records",
        lambda: [
            {
                "route": "claude-subagent",
                "outcome": "started",
                "task_id": "t",
                "repo": str(r),
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            for r in rows
        ],
    )
    return panes.follower_slots({"on": True, "followers": maximum}, root=str(root))


def test_the_picture_shows_each_chats_share(w, monkeypatch, capsys):
    def reply(folder, tokens, at, mid):
        p = w.say(folder)
        with open(p, "a") as f:
            f.write(
                json.dumps(
                    {
                        "type": "assistant",
                        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.123Z", time.gmtime(at)),
                        "message": {
                            "id": mid,
                            "model": "claude-opus-5-6",
                            "content": [],
                            "usage": {"output_tokens": tokens},
                        },
                    }
                )
                + "\n"
            )

    for f in ("top", "low"):
        w.chat(f)
    now = time.time()
    reply("top", 3000, now - 60, "m1")
    reply("top", 3000, now - 60, "m1")  # one reply, written on two lines
    reply("top", 90000, now - 90000, "m0")  # over a day old
    reply("low", 1000, now - 60, "m2")
    w.plan(pie=[("top", 1)])
    monkeypatch.setattr(priority, "cpu_by_chat", lambda recs: {str(w.src / "low"): 2.5, None: 1.0})
    monkeypatch.setattr(usage, "read", lambda **kw: {"why": "no data"})
    rc, out, _ = _run(capsys, "priority")
    assert rc == 0 and "  top: idle, for 10 min; 75% of" in out
    assert "Not placed, so the same until Wai says: low\n" in out
    assert "25% of" in out and "2.5 CPU cores" in out


def test_worktrees_and_subagents_count_for_their_project(w):
    def spend(folder, sub, mid):
        p = session.PROJECTS_DIR / (session.repo_key(w.src / folder) + sub) / "x.jsonl"
        p.parent.mkdir(parents=True)
        p.write_text(
            json.dumps(
                {
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "message": {
                        "id": mid,
                        "model": "claude-opus-5-6",
                        "usage": {"output_tokens": 1_000_000},
                    },
                }
            )
            + "\n"
        )

    spend("app", "", "m1")
    spend("app", "/sid/subagents", "m2")
    spend("app", "--claude-worktrees-one", "m3")
    spend("deep/app2", "", "m4")
    spend("else", "", "m5")
    got = priority.usage_by_project([str(w.src / "app"), str(w.src / "deep/app2")])
    assert got == {str(w.src / "app"): 60.0, str(w.src / "deep/app2"): 20.0, priority.OTHER: 20.0}


def test_cpu_is_put_down_to_the_chat_that_started_the_job(w):
    me = w.chat("alpha")
    busy = subprocess.Popen(["sh", "-c", "while :; do :; done"])
    away = subprocess.Popen(
        ["setsid", "sh", "-c", "while :; do :; done"],
        cwd="/",
        env={
            "CLAUDE_CODE_SESSION_ID": "00000000-0000-0000-0000-000000000001",
            "PATH": os.environ["PATH"],
        },
    )
    try:
        other = {
            "pid": 2**22 + 1,
            "cwd": str(w.src / "beta"),
            "sessionId": "00000000-0000-0000-0000-000000000001",
        }
        used = priority.cpu_by_chat([{**me, "pid": busy.pid}, other], 0.5)
    finally:
        for p in (busy, away):
            p.kill()
            p.wait()
    assert used.get(me["cwd"], 0) > 0.05 and used.get(other["cwd"], 0) > 0.05
