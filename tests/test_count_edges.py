"""What decides who works and what the log counts, each choice on its own: whether Claude comes
first, which follower rows hold a slot, whose usage is whose. A run that broke the code in small
ways (2026-12-28) changed these and turned no test red."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import time

import pytest

import cli
import logrec
import openitems
import ownwork
import panes
import pie
import priority
import session
import tasklog
import usage
from ceo_world import _run, w  # noqa: F401
from cli_harness import _env, m  # noqa: F401
from test_follower_counts import _start, four  # noqa: F401
from test_usage import NOW, _data


def test_followers_may_be_on_while_qwen_is_still_the_default():
    h = usage.headroom(_data(70, 30), NOW)  # 8% under the line: less than a day's share
    assert h["on"] and h["claude_first"] is False
    assert usage.headroom(_data(60, 30), NOW)["claude_first"] is True


def test_why_no_follower_may_start_names_the_first_reason():
    full = {"on": True, "followers": 0, "max": 2, "open": {"app": ["a", "b"]}}
    assert "every slot taken" in usage.closed_why({**full, "kept": ["GAM"]})
    assert "no slot for this work" in usage.closed_why({**full, "open": {}, "kept": ["GAM"]})
    assert "every slot taken" in usage.closed_why({**full, "open": {}})
    assert usage.closed_why({**full, "stop": "past the line"}) == "past the line"


def test_a_second_follower_may_start_while_one_is_open(m, four):
    for what in ("one", "two"):
        code, _, err = m.run("log-route", "claude-subagent", what, "r", "--outcome", "started",
                             "--model", "sonnet", "--why", "design")
        assert code == 0, err
    rows = panes._records()
    assert len(logrec.open_followers(rows)) == 2
    code, _, err = m.run("log-route", "claude-subagent", "three", "r", "--model", "sonnet")
    assert code != 0 and "started and not closed" in err  # a close has to say which


def test_the_leads_own_part_of_a_task_can_have_several_rows(m):
    logrec.write(cli.LOG, {"repo": str(m.root), "task_id": "q", "summary": "s", "reason": "r",
                           "route": "claude-subagent", "outcome": "started"})
    for what in ("close", "first fix", "second fix"):
        route = "claude-subagent" if what == "close" else "claude-self"
        code, _, err = m.run("log-route", route, what, "r", "--for", "q", "--why", "design",
                             "--checked", "suite", *(["--worker-tokens", "5"] * (what == "close")))
        assert code == 0, err


def test_only_a_started_follower_holds_a_slot():
    row = {"task_id": "a", "outcome": "started", "route": "claude-subagent"}
    assert logrec.open_followers([row]) == [row]
    assert logrec.open_followers([{**row, "route": "claude-self"}]) == []
    assert logrec.open_followers([{**row, "outcome": "accepted"}]) == []


def test_a_task_sent_back_before_its_diff_was_read_says_so(m):
    m.send("fix a.txt")
    entry = m.state()["qwens"][0]
    for checked, diffed, read in (("t" * 40, None, False), ("t" * 40, "u" * 40, False),
                                  ("t" * 40, "t" * 40, True), (None, None, False)):
        entry["task"].update(checked_tree=checked, diffed_tree=diffed)
        cli.log_attempt(str(m.root), entry, "sent-back")
        assert panes._records()[-1]["full_diff_read"] is read


def test_a_leads_task_does_not_count_the_owners_own_work_as_an_attempt(m):
    st = m.state()
    st["qwens"][0]["task"] = tasklog._task(m.git("rev-parse", "HEAD"), direct=True)
    session.save(str(m.root), st)
    m.send("fix a.txt")
    assert m.task()["attempts"] == 1 and not m.task()["direct"]
    assert [r for r in panes._records() or [] if r.get("outcome") == "sent-back"] == []


@pytest.mark.parametrize("sid", ["*", "../x/y", "[a-z]*"])
def test_a_session_id_is_never_a_pattern(monkeypatch, tmp_path, sid):
    talk = session.PROJECTS_DIR / "-x" / "someone-elses.jsonl"
    talk.parent.mkdir(parents=True)
    talk.write_text("{}\n")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", sid)
    assert panes.lead_transcript(str(tmp_path)) != talk
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "someone-elses")
    assert panes.lead_transcript(str(tmp_path)) == talk


def test_the_picture_gives_each_project_its_own_numbers(w, monkeypatch, capsys):
    w.chat("top", status="busy")
    w.chat("low", since=7200)
    w.own("top", "tidy the shelves")
    w.plan(pie=[("top", 1), ("low", 1)])
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    monkeypatch.setattr(panes, "_records", lambda: [
        {"route": "claude-subagent", "outcome": "started", "task_id": t, "ts": now,
         "repo": str(w.src / "top")} for t in "ab"])
    monkeypatch.setattr(priority, "cpu_by_chat", lambda recs: {str(w.src / "top"): 2.5})
    out = _run(capsys, "priority")[1]
    top, low = (next(x for x in out.splitlines() if x.startswith(f"  {f}: ")) for f in
                ("top", "low"))
    assert "working" in top and "2.5 CPU cores now; 2 followers open" in top
    assert "idle, for 2 h" in low and "0.0 CPU cores now; 0 followers open" in low
    assert "; now top: tidy the shelves" in next(x for x in out.splitlines() if "top 50%" in x)


def test_a_chat_that_should_stop_holds_no_one_back(w, monkeypatch):
    for f in ("one", "two"):
        w.chat(f, status="busy")
        w.own(f)
    w.plan(pie=[("one", 1), ("two", 1)])
    mine, other = (pie.Slice(str(w.src / f), "") for f in ("one", "two"))
    monkeypatch.setattr(pie, "spent", lambda now=None: {mine: 9, other: 1})
    monkeypatch.setattr(pie, "_qwen_at", lambda: [other.folder])
    ownwork.asks(w.sid("two"))
    w.at("one", monkeypatch)
    assert "two comes first" in pie.refusal(mine.folder)
    assert pie.kept_for(mine.folder, mine, []) == ["two"]
    working = [(r, work, s, "past the line" if s == other else None)
               for r, work, s, _ in pie.at_work()]
    monkeypatch.setattr(pie, "at_work", lambda states=(): working)
    assert pie.refusal(mine.folder) is None and pie.kept_for(mine.folder, mine, []) == []


def test_sections_already_in_order_stay_as_they_are():
    text = "# T\n\n## Open\n\nNone.\n\n\n## Context\n\nx\n\n## Offers\n\nNone.\n"
    assert openitems.order_sections(text) == text
    assert openitems.order_sections("# T\n\n## Offers\n\nNone.\n\n\n\n## Context\n") \
        == "# T\n\n## Offers\n\nNone.\n\n\n\n## Context\n"
    moved = openitems.order_sections("## Offers\n\nb\n\n## Context\n\nc\n\n## Open\n\na\n")
    assert [x for x in moved.split() if len(x) == 1] == ["a", "b", "c"]


def test_a_doc_whose_new_items_got_no_number_says_why(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert "there is no" in openitems.number_new(tmp_path / "doc.md")
    issuer = tmp_path / ".claude" / "issue.py"
    issuer.parent.mkdir()
    for code, why in (("print('no key'); raise SystemExit(1)", "no key"),
                      ("raise SystemExit(1)", "issue.py failed"), ("", None)):
        issuer.write_text(code)
        assert openitems.number_new(tmp_path / "doc.md") == why
