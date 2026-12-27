"""The retro reads the Qwen chats, and the retro fixes that followed."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import hashlib
import time

import cli
import usage

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import _asst, _lead_transcript, _send_check, _usage
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)


# --- the retro for 11-18's fix offers (owner rule, 2026-11-19: build 1-5 and check whether 6 is fixed; if
# not, fix it) ------------------------------------------------------------------------------------

def test_a_third_attempt_is_refused_by_name(m):
    """lead.md: a second failed attempt means discard and do it yourself; the log store got a third."""
    m.send()
    assert m.run("answer", 1, "--sendback", "try again")[0] == 0  # attempt 2
    sent = len(m.buffers())
    code, _, err = m.run("answer", 1, "--sendback", "and again")
    assert code != 0 and "mates discard 1" in err and "yourself" in err
    assert m.task()["attempts"] == 2 and len(m.buffers()) == sent
    assert [r["outcome"] for r in m.log()] == ["sent-back"]
    assert m.run("answer", 1, "plain answer, no new attempt")[0] == 0


def test_every_discard_of_a_task_gives_a_share(m):
    m.send()
    code, _, err = m.run("discard", 1)
    assert code != 0 and "--share" in err and "--fixed" in err and m.task() is not None
    assert m.run("discard", 1, "--failed")[0] == 0  # failed: Qwen's share is 0 by definition
    assert (m.log()[-1]["outcome"], m.log()[-1]["qwen_share"]) == ("failed", 0)
    assert m.run("discard", 1)[0] == 0  # no task: nothing to share


def test_a_takeover_of_an_escalated_task_points_to_fixed(m):
    m.send()
    tid = m.task()["id"]
    assert m.run("discard", 1, "--share", "40")[0] == 0
    code, _, err = m.run("log-route", "claude-self", "finished from Qwen's diff", "review fixes", "--for", tid)
    assert code == 0 and "escalated" in err and "--fixed" in err
    m.send("next")
    tid = m.task()["id"]
    assert m.run("diff", 1)[0] == 0  # --fixed needs the diff read in full
    assert m.run("discard", 1, "--fixed", "--share", "60")[0] == 0
    code, _, err = m.run("log-route", "claude-self", "fixes", "review fixes", "--for", tid)
    assert code == 0 and "--fixed" not in err


def test_a_follower_logs_a_start_and_a_close_that_names_it(m, monkeypatch):
    monkeypatch.setattr(usage, "read", lambda *a, **k: {"on": True, "day": 3, "followers": 2})
    code, out, err = m.run("log-route", "claude-subagent", "survey, haiku", "wide read",
                           "--outcome", "started", "--model", "haiku")
    assert code == 0, err
    sid = m.log()[-1]["task_id"]
    assert sid in out and m.log()[-1]["outcome"] == "started"
    code, _, err = m.run("log-route", "claude-subagent", "survey merged", "wide read")
    assert code != 0 and sid in err and "--for" in err and len(m.log()) == 1
    assert m.run("log-route", "claude-subagent", "survey merged", "wide read", "--for", sid)[0] == 0
    assert m.log()[-1]["for_task"] == sid
    assert m.run("log-route", "claude-subagent", "one-shot, haiku", "small")[0] == 0  # nothing open


def test_follower_and_self_rows_record_the_followers_switch(m, monkeypatch):
    monkeypatch.setattr(usage, "read", lambda *a, **k: {"on": False, "day": 1, "endgame": False})
    assert m.run("log-route", "claude-subagent", "survey, haiku", "wide read")[0] == 0
    assert m.log()[-1]["followers"] == {"state": "off", "day": 1}
    monkeypatch.setattr(usage, "read", lambda *a, **k: {"on": True, "day": 7, "endgame": True})
    assert m.run("log-route", "claude-subagent", "survey 2, sonnet", "wide read")[0] == 0
    assert m.log()[-1]["followers"] == {"state": "endgame", "day": 7}
    monkeypatch.setattr(usage, "read", lambda *a, **k: {"on": False, "why": "no usable usage data"})
    assert m.run("log-route", "claude-subagent", "survey 3, haiku", "wide read")[0] == 0
    assert m.log()[-1]["followers"] == {"state": "off", "day": None, "why": "no usable usage data"}
    # a self row too, since 2026-12-25: its reason may be that followers were off
    assert m.run("log-route", "claude-self", "mine", "small")[0] == 0
    assert m.log()[-1]["followers"] == {"state": "off", "day": None, "why": "no usable usage data"}


def test_a_takeover_row_counts_the_fixes_made_before_the_discard(m):
    """The lead fixes Qwen's diff, then discards and logs its takeover a second later: the window
    must reach back past the task's closing row (4 takeover rows logged 0 tokens on 11-18)."""
    import logrec
    now = time.time()
    repo = str(m.root.resolve())

    def line(task, outcome, ago, route="qwen"):
        logrec.append(cli.LOG, {"repo": repo, "task_id": task, "summary": "s", "route": route, "reason": "r",
                                "outcome": outcome, "lead_tokens": 0,  # a Qwen close measures
                                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - ago))})
    line("other", "accepted", 400)
    line("X", "sent-back", 200)
    line("X", "escalated", 5)
    _lead_transcript(m, [_asst(now - 300, "old", "ls", _usage(9000, 0, 9000, 9000)),
                         _asst(now - 100, "fix", "uv run pytest", _usage(10, 100, 5, 1000))])
    assert m.run("log-route", "claude-self", "finished X", "review fixes", "--for", "X")[0] == 0
    assert m.log()[-1]["lead_tokens"] == 115  # since the sent-back row, not since the closing one


def test_a_sent_back_row_names_the_check_it_was_sent_with(m):
    """The retro for 11-18: sent-back rows logged check: null although send_check was set."""
    assert _send_check(m, "test -f done.txt")[0] == 0
    m.run("check", 1)  # a review clears the check fields; the row still names the send's check
    assert m.run("answer", 1, "--sendback", "not yet")[0] == 0
    assert m.run("discard", 1, "--share", "0")[0] == 0
    for rec in m.log():
        assert rec["check"] == "test -f done.txt", rec["outcome"]
        assert rec["check_sha"] == hashlib.sha256(b"test -f done.txt").hexdigest()


# --- retro fixes, 2026-11-23 (owner rule: build them all) -------------------------------------------
# The lead merges Qwen's text under its own commit when it closes with --fixed, so --fixed needs
# Qwen's whole diff read first (retros for 11-19 and 11-20: two fixed closes logged as not fully
# read, one after a pane restart with tree: null).

def test_discard_fixed_refuses_until_the_diff_is_read_in_full(m):
    m.send()
    (m.wt / "a.txt").write_text("changed\n")
    code, _, err = m.run("discard", 1, "--fixed", "--share", "60")
    assert code != 0 and "mates diff 1" in err and m.task() is not None


def test_discard_fixed_after_a_full_diff_logs_the_snapshot_read(m):
    m.send()
    (m.wt / "a.txt").write_text("changed\n")
    assert m.run("diff", 1)[0] == 0
    diffed = m.task()["diffed_tree"]
    assert m.run("discard", 1, "--fixed", "--share", "60")[0] == 0
    rec = m.log()[-1]
    assert rec["outcome"] == "accepted-with-fixes" and rec["tree"] == diffed and rec["full_diff_read"] is True


def test_discard_fixed_refuses_a_diff_of_an_older_snapshot(m):
    m.send()
    (m.wt / "a.txt").write_text("first\n")
    assert m.run("diff", 1)[0] == 0
    (m.wt / "a.txt").write_text("second\n")  # Qwen kept working after the read
    code, _, err = m.run("discard", 1, "--fixed", "--share", "60")
    assert code != 0 and "mates diff 1" in err


# The retro for 11-21: an escalation closed at share 0 with no cause anywhere in the log.

def test_discard_records_a_short_cause(m):
    m.send()
    assert m.run("discard", 1, "--share", "0", "--cause", "runtime missing pytest")[0] == 0
    assert m.log()[-1]["cause"] == "runtime missing pytest"


def test_discard_cause_must_be_short(m):
    m.send()
    code, _, err = m.run("discard", 1, "--share", "0", "--cause", "x" * 121)
    assert code != 0 and "--cause" in err and m.task() is not None


def test_send_logs_a_started_row_that_the_closing_row_pairs_with(m):
    m.send("fix a.txt")
    (row,) = m.log(started=True)
    assert (row["outcome"], row["route"], row["task_id"]) == ("started", "qwen", m.task()["id"])
    assert row["summary"] == "fix a.txt" and row["pane"] == 1
    assert m.run("discard", 1, "--share", "0")[0] == 0
    rows = m.log(started=True)
    assert [r["outcome"] for r in rows] == ["started", "escalated"]
    assert rows[0]["task_id"] == rows[1]["task_id"]


def test_send_summary_flag_sets_the_log_summary(m):
    m.send("first line of the brief\nmore", "--summary", "short one-liner")
    m.run("discard", 1, "--share", "0")
    assert {r["summary"] for r in m.log(started=True)} == {"short one-liner"}


def test_send_summary_flag_refuses_over_120_chars(m):
    code, _, err = m.run("send", 1, "--reason", "r", "--summary", "x" * 121, "fix a.txt")
    assert code != 0 and "--summary" in err and m.log(started=True) == []


def test_answer_update_is_recorded_as_an_update_not_a_question(m):
    m.send("fix a.txt")
    code, _, err = m.run("answer", 1, "--update", "also touch b.txt")
    assert code == 0, err
    t = m.task()
    assert t["updates"] == ["also touch b.txt"] and t["questions"] == []
    assert "also touch b.txt" in m.buffers()[-1]
    code, _, err = m.run("answer", 1, "plain answer")
    assert code == 0, err
    assert m.task()["questions"] == [{"q": None, "a": "plain answer"}]
    m.run("discard", 1, "--share", "0")
    rec = m.log()[-1]
    assert rec["updates"] == ["also touch b.txt"] and rec["questions"] == [{"q": None, "a": "plain answer"}]


def test_diff_prints_the_lines_that_raised_an_owner_quote_flag(m):
    m.send()
    (m.wt / "a.txt").write_text('Wai: "go ahead"\x1b[31m ' + "y" * 300 + "\nplain\n")
    code, out, _ = m.run("diff", 1)
    assert code == 0
    assert "owner-quote:a.txt" in out
    i = out.index("flags:")
    shown_lines = out[i:out.index("+++ b/a.txt")]
    assert 'a.txt: Wai: "go ahead"?[31m ' in shown_lines
    assert "\x1b" not in out
    row = next(x for x in shown_lines.splitlines() if x.startswith("a.txt: "))
    assert len(row) <= len("a.txt: ") + 200


def test_log_route_warns_on_a_row_right_after_the_previous_one(m):
    _lead_transcript(m, [])  # row one measured: a row that did not starts no window
    assert m.run("log-route", "claude-self", "one", "r")[0] == 0
    code, _, err = m.run("log-route", "claude-self", "two", "r")
    assert code == 0 and "when it ends, not in a batch" in err


def test_log_route_back_to_back_rows_split_the_window_once(m):
    now = time.time()
    _lead_transcript(m, [_asst(now - 500, "a", None, _usage(0, 0, 70, 0)),
                         _asst(now - 400, "b", None, _usage(0, 0, 30, 0))])
    assert m.run("log-route", "claude-self", "one", "r")[0] == 0
    assert m.run("log-route", "claude-self", "two", "r")[0] == 0
    assert m.run("log-route", "claude-self", "three", "r")[0] == 0
    assert [x["lead_output"] for x in m.log()[-2:]] == [0, 0]


def test_open_items_run_open_then_offers_then_checks_and_keep_their_numbers():
    """The doc runs Open, Offers, Your checks (owner rule, 2026-12-10), and an item keeps its number
    for good (owner rule, 2026-12-26)."""
    import openitems
    doc = ("# X\n\n## Open\n\n**2. A?**\n\n## Your checks\n\n**1. Look.**\n\n"
           "## Offers\n\n**MTS-9.** Fix it.\n\n**4.** Fix that.\n\n## In progress\n\nrows\n")
    out = openitems.order_sections(doc)
    heads = [l for l in out.splitlines() if l.startswith("## ")]
    assert heads == ["## Open", "## Offers", "## Your checks", "## In progress"]
    order = ["**2. A?**", "**MTS-9.** Fix it.", "**4.** Fix that.", "**1. Look.**"]
    assert [out.index(x) for x in order] == sorted(out.index(x) for x in order)
    assert openitems.order_sections(out) == out  # already in order: unchanged


def test_follower_rows_record_claude_first_and_the_margin(m, monkeypatch):
    """The retro for 12-10 could not tell whether Claude-first was in force for a follower row."""
    h = {"on": True, "day": 4, "endgame": False, "followers": 4, "claude_first": True,
         "left": 33.27}
    monkeypatch.setattr(usage, "read", lambda *a, **k: h)
    code = m.run("log-route", "claude-subagent", "one-shot, opus", "small", "--model", "opus")[0]
    assert code == 0
    f = m.log()[-1]["followers"]
    assert f["claude_first"] is True and f["under_pace"] == 33.3


def test_rows_record_the_open_and_the_free_follower_slots(m, monkeypatch):
    """The retro for 12-26: rows said that every slot was taken while their field said on, max 1."""
    h = {"on": True, "day": 4, "endgame": False, "followers": 1, "left": 5.0}
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(h))
    start = ("log-route", "claude-subagent", "survey", "wide", "--outcome", "started")
    assert m.run(*start, "--model", "haiku")[0] == 0
    f = m.log()[-1]["followers"]
    assert (f["max"], f["open"], f["free"]) == (1, 0, 1) and "held" not in f
    assert m.run("log-route", "claude-self", "small fix", "no slot")[0] == 0
    f = m.log()[-1]["followers"]
    assert (f["max"], f["open"], f["free"]) == (1, 1, 0) and "every slot taken" in f["held"]
