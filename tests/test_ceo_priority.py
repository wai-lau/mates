"""Wai's order of projects and their shares of the Claude usage (mates priority): what it shows, who
may save it, and how it splits the Claude follower slots."""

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


def _own(monkeypatch, w, folder, maximum, rows=()):
    """The slots of a folder whose chat does work it chose itself."""
    if not (w.src / folder).exists():
        w.chat(folder)
    w.own(folder)
    w.at(folder, monkeypatch)
    return _slots(monkeypatch, w.src / folder, maximum, rows)


def test_a_slot_is_kept_for_a_higher_project_that_is_working(w, monkeypatch):
    for f, s in (("top", "busy"), ("mid", "idle"), ("low", "busy")):
        w.chat(f, status=s)
    w.config("priorities", f"# note\n{w.src}/top\n{w.src}/mid\n{w.src}/low\n")
    low = _own(monkeypatch, w, "low", 1)
    assert (low["followers"], low["kept"]) == (0, ["top"])
    assert "kept for top, which Wai puts first" in usage.closed_why(low)
    assert _own(monkeypatch, w, "other", 2)["kept"] == ["top", "low"]  # not listed: after them all
    assert _own(monkeypatch, w, "top", 1)["followers"] == 1


def test_no_slot_is_kept_once_the_higher_project_has_its_follower(w, monkeypatch):
    w.chat("top", status="busy")
    w.config("priorities", f"{w.src}/top\n{w.src}/low\n")
    s = _own(monkeypatch, w, "low", 2, rows=[w.src / "top"])
    assert (s["followers"], s["kept"]) == (1, [])


def test_with_no_order_the_slots_are_as_before(w, monkeypatch):
    w.chat("top", status="busy")
    s = _own(monkeypatch, w, "low", 2)
    assert (s["followers"], s["kept"]) == (2, [])


def test_only_the_ceo_or_the_owners_shell_sets_the_order(w, monkeypatch, capsys):
    for f in ("a", "b"):
        (w.src / f).mkdir()
    monkeypatch.setenv("CLAUDECODE", "1")
    rc, _, err = _run(capsys, "priority", "a", "--note", "x")
    assert rc == 2 and "only the CEO" in err and not priority.path().exists()
    monkeypatch.setenv("MATES_CEO", "1")
    assert _run(capsys, "priority", "b", "a")[0] == 2  # the owner's words are needed
    rc, out, _ = _run(capsys, "priority", "b", "a", "b", "--note", "b first\nthen a")
    assert rc == 0 and "highest first: b, a" in out
    assert priority.order() == [str(w.src / "b"), str(w.src / "a")]
    assert "# b first then a\n" in priority.path().read_text()
    assert _run(capsys, "priority", "--clear")[0] == 0 and priority.order() == []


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
    w.config("priorities", f"{w.src}/top\n")
    monkeypatch.setattr(priority, "cpu_by_chat", lambda recs: {str(w.src / "low"): 2.5, None: 1.0})
    monkeypatch.setattr(usage, "read", lambda **kw: {"why": "no data"})
    rc, out, _ = _run(capsys, "priority")
    assert rc == 0 and "1. top: idle, for 10 min; 75% of" in out
    assert (
        out.index("Not in the order") < out.index("  low:")
        and "25% of" in out
        and "2.5 CPU cores" in out
    )


def _used(monkeypatch, w, **pct):
    monkeypatch.setattr(
        priority,
        "usage_by_project",
        lambda projects, now=None: {
            priority.OTHER if k == "other" else str(w.src / k): v for k, v in pct.items()
        },
    )


def test_a_project_over_its_share_starts_no_follower_while_one_under_works(w, monkeypatch):
    w.chat("top", status="busy")
    w.chat("low", status="busy")
    w.config("priorities", f"{w.src}/top\t60\n{w.src}/low\t20\n")
    _used(monkeypatch, w, top=30, low=50, other=20)
    monkeypatch.setattr(priority, "kept_for", lambda *a: [])
    low = _own(monkeypatch, w, "low", 4)
    assert low["followers"] == 0 and usage.closed_why(low) == (
        "low used 50% of the last day's Claude usage against a share of 20%, "
        "and a project under its share is working"
    )
    assert "low used 50%" in usage.report(
        {**low, "aggr": 1, "used": 9, "allowed": 20, "left": 11, "day": 3, "five_hour": 3}
    )
    assert _own(monkeypatch, w, "top", 4)["followers"] == 4
    assert _own(monkeypatch, w, "misc", 4)["followers"] == 4  # the others: 20% of the 20% left
    _used(monkeypatch, w, top=30, low=20, other=50)
    assert "not in Wai's order used 50%" in usage.closed_why(_own(monkeypatch, w, "misc", 4))


def test_being_over_a_share_costs_nothing_when_nobody_else_works(w, monkeypatch):
    w.chat("top", status="idle")
    w.config("priorities", f"{w.src}/top\t60\n{w.src}/low\t20\n")
    _used(monkeypatch, w, top=10, low=90)
    assert _own(monkeypatch, w, "low", 4)["followers"] == 4


def test_shares_are_saved_and_checked(w, monkeypatch, capsys):
    for f in ("a", "b", "c"):
        (w.src / f).mkdir()
    rc, out, _ = _run(capsys, "priority", "a=60", "b", "c=20", "--note", "x")
    assert rc == 0 and "a 60%, b, c 20%" in out
    assert priority.shares() == {str(w.src / "a"): 60, str(w.src / "b"): None, str(w.src / "c"): 20}
    assert priority.share_table()[priority.OTHER][1] == 20
    for bad in (("a=60", "b=50"), ("a=0",), ("a=x",)):
        assert _run(capsys, "priority", *bad, "--note", "x")[0] == 2
    assert priority.shares()[str(w.src / "a")] == 60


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
