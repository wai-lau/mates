"""Chat with an idle Qwen pane: Claude first, the purpose, the closing result, `answer --wait`,
and the lead tokens that chat rows do not measure."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

import json
import time

import pytest

import cli
import loadguard
import logrec
import session
import usage

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import EMPTY_BOX, IDLE_FOOTER, SPIN_FOOTER
from cli_harness import _asst, _capture, _lead_transcript, _usage, _used_screen
from cli_harness import _idle_since, _old_chat, _reap
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)

PURPOSE = ("--purpose", "compare two parsers")
FIRST = {"on": True, "claude_first": True, "endgame": False, "left": 33.3}
TURBO = {"on": True, "claude_first": True, "endgame": True, "to_reset": 7200}


def _usage_says(monkeypatch, h):
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(h))


def _set_task(m, task):
    st = m.state()
    st["qwens"][0]["task"] = task
    session.save(str(m.root), st)


def _busy_polls(monkeypatch, answers, at=None):
    """cli.busy answers from `answers` (the last one repeats); `at` maps a call number (from 1)
    to what happens during that call. Returns the list of answers given."""
    given = []

    def busy(*a, **k):
        given.append(answers[min(len(given), len(answers) - 1)])
        if at and len(given) in at:
            at[len(given)]()
        return given[-1]
    monkeypatch.setattr(cli, "busy", busy)
    return given


# --- Claude first --------------------------------------------------------------------------

@pytest.mark.parametrize(("h", "words"), [(FIRST, "Claude first"), (TURBO, "turbo mode")])
def test_chat_refuses_while_claude_comes_first(m, monkeypatch, h, words):
    _usage_says(monkeypatch, h)
    code, _, err = m.run("answer", 1, *PURPOSE, "hello")
    assert code == 2 and words in err and "--why-qwen" in err
    assert len(err.strip().splitlines()) == 1 and m.buffers() == [] and m.log() == []


@pytest.mark.parametrize("h", [FIRST, TURBO])
def test_chat_with_a_reason_for_qwen_goes_and_logs_it(m, monkeypatch, h):
    _usage_says(monkeypatch, h)
    code, _, err = m.run("answer", 1, *PURPOSE, "--why-qwen", "it holds the context", "hello")
    assert code == 0, err
    assert m.log()[-1]["why_qwen"] == "it holds the context"


@pytest.mark.parametrize("h", [FIRST, {"on": False}])
@pytest.mark.parametrize("why", ["", "  \n"])
def test_chat_refuses_a_blank_reason(m, monkeypatch, h, why):
    _usage_says(monkeypatch, h)
    code, _, err = m.run("answer", 1, *PURPOSE, "--why-qwen", why, "hello")
    assert code == 2 and "--why-qwen" in err and m.buffers() == []


def test_chat_in_a_qwen_always_repo_passes_claude_first(m, monkeypatch, tmp_path):
    _usage_says(monkeypatch, FIRST)
    f = tmp_path / "qwen-always"
    f.write_text(f"{m.root}\n")
    monkeypatch.setattr(loadguard, "QWEN_ALWAYS", f)
    code, _, err = m.run("answer", 1, *PURPOSE, "hello")
    assert code == 0, err


@pytest.mark.parametrize("h", [{"on": False}, {"on": False, "endgame": True, "to_reset": 7200}])
def test_chat_goes_when_claude_does_not_come_first(m, monkeypatch, h):
    _usage_says(monkeypatch, h)
    code, _, err = m.run("answer", 1, *PURPOSE, "hello")
    assert code == 0, err
    assert "why_qwen" not in m.log()[-1]


@pytest.mark.parametrize("flags", [(), ("--sendback",)])
def test_claude_first_leaves_an_open_task_alone(m, monkeypatch, flags):
    m.send()
    _usage_says(monkeypatch, FIRST)
    code, _, err = m.run("answer", 1, *flags, "use b")
    assert code == 0, err


@pytest.mark.parametrize("flags", [PURPOSE, ("--why-qwen", "it holds the context")])
def test_chat_options_are_refused_on_an_open_task(m, flags):
    m.send()
    n = len(m.buffers())
    code, _, err = m.run("answer", 1, *flags, "use b")
    assert code == 2 and "open task" in err and len(m.buffers()) == n


# --- the purpose ---------------------------------------------------------------------------

@pytest.mark.parametrize("flags", [(), ("--purpose", ""), ("--purpose", "  "),
                                   ("--purpose", "x" * 121), ("--purpose", "two\nlines")])
def test_chat_needs_a_one_line_purpose(m, flags):
    code, _, err = m.run("answer", 1, *flags, "hello")
    assert code == 2 and "--purpose" in err and len(err.strip().splitlines()) == 1
    assert m.buffers() == [] and m.log() == []


def test_chat_row_holds_the_purpose_and_never_the_message(m):
    text = "SECRET-WORDS in the message"
    purpose = "x" * 120
    assert m.run("answer", 1, "--purpose", purpose, text)[0] == 0
    (rec,) = m.log()
    assert (rec["event"], rec["summary"], rec["message_chars"]) == ("chat", purpose, len(text))
    assert "SECRET-WORDS" not in cli.LOG.read_text()


# --- the closing result --------------------------------------------------------------------

def _chat(m, times=1):
    for _ in range(times):
        code, _, err = m.run("answer", 1, *PURPOSE, "hello")
        assert code == 0, err


def test_close_chat_logs_the_result_and_the_count_since_the_last_close(m):
    _chat(m, 2)
    sent = m.buffers()
    code, out, err = m.run("answer", 1, "--close-chat", "parser b is\nfaster")
    assert code == 0, err
    rec = m.log()[-1]
    assert (rec["event"], rec["route"], rec["outcome"]) == ("chat-result", "pane", "closed")
    assert (rec["summary"], rec["chat_messages"], rec["pane"]) == ("parser b is faster", 2, 1)
    assert m.buffers() == sent and "2" in out
    code, _, err = m.run("answer", 1, "--close-chat", "again")
    assert code == 2 and "no chat" in err and len(m.log()) == 3
    _chat(m)
    assert m.run("answer", 1, "--close-chat", "again")[0] == 0
    assert m.log()[-1]["chat_messages"] == 1


def test_close_chat_needs_no_room_no_claude_first_check_and_no_pane(m, monkeypatch):
    _chat(m)
    _usage_says(monkeypatch, FIRST)
    monkeypatch.setattr(loadguard, "load_refusal", lambda *a, **k: "no room")
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    assert m.run("answer", 1, "--close-chat", "done")[0] == 0  # a busy pane
    m.no_panes()
    st = m.state()
    st["qwens"][0].update(chat_count=3, closed=True)
    session.save(str(m.root), st)
    assert m.run("answer", 1, "--close-chat", "done")[0] == 0  # no pane at all
    assert m.log()[-1]["chat_messages"] == 3


def test_an_idle_close_names_a_chat_without_a_result_until_it_is_logged(m):
    _chat(m, 2)
    st = m.state()
    st["qwens"][0]["chat_ts"] = time.time() - 1900
    session.save(str(m.root), st)
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    _reap(m)
    row = m.log()[-1]
    assert (row["event"], row["chat_messages"]) == ("idle-close", 2)
    assert "no result logged" in row["reason"]
    for _ in range(2):
        err = m.run("parallel", "off", "--reason", "r")[2]
        assert "chat of 2 message(s)" in err and 'mates answer 1 --close-chat "<result>"' in err
    code, _, err = m.run("answer", 1, "--close-chat", "the draft was kept")
    assert code == 0 and "no result" not in err
    assert m.log()[-1]["chat_messages"] == 2
    assert "no result" not in m.run("parallel", "off", "--reason", "r")[2]


def test_an_idle_close_after_a_closed_chat_says_nothing(m):
    _chat(m)
    m.run("answer", 1, "--close-chat", "done")
    _idle_since(m, 1900)
    _old_chat(m, 1900)
    _reap(m)
    assert m.log()[-1]["event"] == "idle-close" and "chat_messages" not in m.log()[-1]
    assert "no result" not in m.run("parallel", "off", "--reason", "r")[2]


def test_a_chat_after_a_send_refused_over_unmerged_work_warns(m):
    (m.wt / "a.txt").write_text("qwen's work\n")
    _, _, err = m.run("answer", 1, *PURPOSE, "hello")
    assert "unchecked" not in err  # no send was refused
    assert "not merged" in m.run("send", 1, "--reason", "r", "fix a.txt")[2]
    code, _, err = m.run("answer", 1, *PURPOSE, "fix a.txt")
    assert code == 0 and "unchecked" in err and "mates discard 1" in err
    assert m.run("discard", 1, "--failed")[0] == 0
    assert "unchecked" not in m.run("answer", 1, *PURPOSE, "hello")[2]


def test_close_chat_refuses_while_a_task_is_open_and_keeps_the_count(m):
    _chat(m)
    m.send()
    rows = len(m.log())
    code, _, err = m.run("answer", 1, "--close-chat", "done")
    assert code == 2 and "open task" in err and len(m.log()) == rows
    _set_task(m, None)
    assert m.run("answer", 1, "--close-chat", "done")[0] == 0
    assert m.log()[-1]["chat_messages"] == 1


@pytest.mark.parametrize("more", [("some text",), ("--sendback",), ("--update", "x"), ("--wait",),
                                  PURPOSE])
def test_close_chat_stands_alone(m, more):
    _chat(m)
    code, _, err = m.run("answer", 1, "--close-chat", "done", *more)
    assert code == 2 and "--close-chat" in err and len(m.log()) == 1 and len(m.buffers()) == 1


def test_close_chat_refuses_a_blank_result(m):
    _chat(m)
    assert m.run("answer", 1, "--close-chat", " ")[0] == 2 and len(m.log()) == 1


# --- answer --wait -------------------------------------------------------------------------

def test_wait_then_chat_needs_two_idle_polls_in_a_row(m, monkeypatch):
    given = _busy_polls(monkeypatch, [True, False, True, False, False])
    code, _, err = m.run("answer", 1, *PURPOSE, "--wait", "hello")
    assert code == 0, err
    assert m.buffers() == ["[from Claude] hello"]
    assert given == [True, False, True, False, False, False]  # the last: the guards, run again


@pytest.mark.parametrize(("flags", "attempts"), [((), 1), (("--sendback",), 2)])
def test_wait_then_answer_on_an_open_task(m, monkeypatch, flags, attempts):
    m.send()
    _busy_polls(monkeypatch, [True, True, False])
    code, _, err = m.run("answer", 1, *flags, "--wait", "use b")
    assert code == 0, err
    assert m.buffers()[-1].startswith("[from Claude] use b") and m.task()["attempts"] == attempts


def test_wait_reads_the_real_screen(m):
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    code, _, err = m.run("answer", 1, *PURPOSE, "--wait", "--wait-timeout", "0.3", "hello")
    assert code == 1 and "nothing was sent" in err and m.buffers() == [] and m.log() == []
    _capture(m, _used_screen(EMPTY_BOX, IDLE_FOOTER))
    assert m.run("answer", 1, *PURPOSE, "--wait", "hello")[0] == 0


def test_wait_does_not_take_a_fresh_paste_for_idle(m):
    """Right after a paste the old reply is still the newest one: the reply to come counts."""
    m.ses("ses_1", updated_s=time.time() - 50)
    m.msg("ses_1", "assistant", time.time() - 60, completed_s=time.time() - 50, finish="stop")
    m.send("next", "--continue")
    n = len(m.buffers())
    code, _, _ = m.run("answer", 1, "--wait", "--wait-timeout", "0.3", "one more thing")
    assert code == 1 and len(m.buffers()) == n


def test_wait_times_out_on_the_default_of_mates_wait(m, monkeypatch):
    monkeypatch.setattr(cli, "WAIT_DEFAULT_S", 0.2)
    _busy_polls(monkeypatch, [True])
    code, _, err = m.run("answer", 1, *PURPOSE, "--wait", "hello")
    assert code == 1 and "nothing was sent" in err and m.buffers() == []


@pytest.mark.parametrize("change", ["closed", "replaced", "sent again"])
@pytest.mark.parametrize("when", [1, 3])  # while busy; during the last idle poll
def test_wait_refuses_when_the_task_changed(m, monkeypatch, change, when):
    m.send()
    n, task = len(m.buffers()), m.task()
    new = {"closed": None, "replaced": dict(task, id="other"),
           "sent again": dict(task, attempts=2)}[change]
    _busy_polls(monkeypatch, [True, False, False], at={when: lambda: _set_task(m, new)})
    code, _, err = m.run("answer", 1, "--wait", "use b")
    assert code == 2 and "changed" in err and len(m.buffers()) == n
    assert m.task() == new and m.log() == []


def test_wait_refuses_when_a_task_was_sent_to_a_chat_pane(m, monkeypatch):
    m.send()
    task, n = m.task(), len(m.buffers())
    _set_task(m, None)
    _busy_polls(monkeypatch, [True, False, False], at={3: lambda: _set_task(m, task)})
    code, _, err = m.run("answer", 1, *PURPOSE, "--wait", "hello")
    assert code == 2 and "changed" in err and len(m.buffers()) == n and m.log() == []


def test_wait_runs_the_guards_again(m, monkeypatch):
    _busy_polls(monkeypatch, [True, False], at={3: lambda: _usage_says(monkeypatch, FIRST)})
    code, _, err = m.run("answer", 1, *PURPOSE, "--wait", "hello")
    assert code == 2 and "Claude first" in err and m.buffers() == []
    _usage_says(monkeypatch, {"on": False})
    typed = _used_screen(["  ┃", "  ┃  half a sentence", "  ┃"], IDLE_FOOTER)
    _busy_polls(monkeypatch, [True, False], at={3: lambda: _capture(m, typed)})
    code, _, err = m.run("answer", 1, *PURPOSE, "--wait", "hello")
    assert code == 2 and "half a sentence" in err and m.buffers() == []


def test_wait_logs_an_overridden_load_guard_once(m, monkeypatch):
    monkeypatch.setattr(loadguard, "load_refusal", lambda *a, **k: "no room")
    _busy_polls(monkeypatch, [True, False])
    assert m.run("answer", 1, *PURPOSE, "--wait", "hello")[0] == 2 and m.buffers() == []
    assert m.run("answer", 1, *PURPOSE, "--wait", "--despite-load", "hello")[0] == 0
    assert [r["event"] for r in m.log()] == ["despite-load", "chat"]


def test_wait_stops_on_a_pane_that_went_away(m, monkeypatch):
    _busy_polls(monkeypatch, [True], at={1: m.no_panes})
    code, _, err = m.run("answer", 1, *PURPOSE, "--wait", "hello")
    assert code == 2 and "gone" in err and m.buffers() == []


@pytest.mark.parametrize(("task", "flags", "form"), [
    (False, PURPOSE, 'mates answer 1 --wait --purpose "<few words>" "<text>"'),
    (False, (*PURPOSE, "--why-qwen", "PRIVATE"),
     'mates answer 1 --wait --purpose "<few words>" --why-qwen "<specific reason>" "<text>"'),
    (True, (), 'mates answer 1 --wait "<text>"'),
    (True, ("--sendback", "--clear-box"), 'mates answer 1 --wait --sendback --clear-box "<text>"'),
])
def test_the_busy_refusal_prints_the_wait_form_without_the_message(m, task, flags, form):
    if task:
        m.send()
    n = len(m.buffers())
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    code, _, err = m.run("answer", 1, *flags, "PRIVATE")
    assert code == 2 and "busy" in err and form in err and len(m.buffers()) == n
    assert "PRIVATE" not in (cli.LOG.parent / "feedback.jsonl").read_text()  # refusals are logged


def test_the_busy_refusal_of_an_update_prints_its_wait_form(m):
    m.send()
    _capture(m, _used_screen(EMPTY_BOX, SPIN_FOOTER))
    code, _, err = m.run("answer", 1, "--update", "also b")
    assert code == 2 and 'mates answer 1 --wait --update "<text>"' in err


def test_wait_timeout_needs_wait(m):
    code, _, err = m.run("answer", 1, *PURPOSE, "--wait-timeout", "5", "hello")
    assert code == 2 and "--wait" in err and m.buffers() == []


# --- the lead's tokens across rows that measure none ---------------------------------------

def _row(m, ago, **kw):
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))
    logrec.write(cli.LOG, {"repo": str(m.root), "task_id": f"t{ago}", "summary": "s",
                           "route": "pane", "reason": "r", "outcome": "closed", "ts": ts, **kw})


def test_tokens_before_a_chat_reach_the_next_row_once(m):
    now = time.time()
    _row(m, 900, route="claude-self", outcome="accepted", lead_tokens=7,
         lead_measure="since the previous row")
    for ago, event in ((600, "chat"), (400, "interrupt"), (200, "chat-result")):
        _row(m, ago, event=event)
    _lead_transcript(m, [_asst(now - t, f"m{t}", None, _usage(0, 0, out, 0))
                         for t, out in ((950, 1000), (700, 100), (500, 20), (100, 3))])
    assert m.run("log-route", "claude-self", "one", "r", "--why", "design")[0] == 0
    assert m.log()[-1]["lead_tokens"] == 123  # not the 1000 the first row holds
    assert m.run("log-route", "claude-self", "two", "r", "--why", "design")[0] == 0
    assert m.log()[-1]["lead_tokens"] == 0  # counted once


def test_a_takeover_window_also_passes_over_unmeasured_rows(m):
    now = time.time()
    _row(m, 900, route="claude-self", outcome="accepted", lead_tokens=7)
    _row(m, 600, event="chat")
    _row(m, 300, route="qwen", outcome="escalated", lead_tokens=5, task_id="q1")
    _lead_transcript(m, [_asst(now - t, f"m{t}", None, _usage(0, 0, out, 0))
                         for t, out in ((950, 1000), (700, 100), (500, 20), (100, 3))])
    args = ("claude-self", "fix", "r", "--why", "design", "--for", "q1")
    assert m.run("log-route", *args)[0] == 0
    assert m.log()[-1]["lead_tokens"] == 123


def _rec(**kw):
    return {"repo": "r", "task_id": "t", "summary": "s", "route": "pane", "reason": "r",
            "outcome": "closed", **kw}


def test_last_ts_starts_at_the_newest_row_that_measured(tmp_path):
    p = tmp_path / "log.jsonl"
    old = {"route": "qwen", "outcome": "accepted"}  # a row from before lead_measure
    logrec.write(p, _rec(**old, ts="1970-01-01T00:01:00Z", lead_tokens=4))
    logrec.write(p, _rec(ts="1970-01-01T00:02:00Z", event="chat"))
    logrec.write(p, _rec(route="claude-self", ts="1970-01-01T00:03:00Z", lead_tokens=None,
                         lead_measure="unmeasured"))
    assert logrec.last_ts(p, "r") == 60
    logrec.write(p, _rec(route="claude-self", ts="1970-01-01T00:04:00Z", lead_tokens=0))
    assert logrec.last_ts(p, "r") == 240  # 0 is a measurement
    logrec.write(p, _rec(**old, task_id="q", ts="1970-01-01T00:05:00Z", lead_tokens=9))
    assert (logrec.last_ts(p, "r"), logrec.last_ts(p, "r", skip_close_of="q")) == (300, 240)


def test_last_ts_without_a_measured_row_is_none(tmp_path):
    p = tmp_path / "log.jsonl"
    logrec.write(p, _rec(event="chat"))
    assert logrec.last_ts(p, "r") is None


def test_the_new_fields_validate():
    json.dumps(logrec.validate(_rec(message_chars=3, why_qwen="x", chat_messages=2)))


def test_close_chat_takes_pieces_the_check_and_the_share(m):
    _chat(m, 2)
    code, _, err = m.run("answer", 1, "--close-chat", "two chapters", "--pieces", "ch 4, ch 5",
                         "--checked", "lint and the review", "--share", "80")
    assert code == 0, err
    row = m.log()[-1]
    got = (row["pieces"], row["checked"], row["qwen_share"])
    assert got == ("ch 4, ch 5", "lint and the review", 80)


def test_a_long_chat_closed_without_them_warns(m):
    _chat(m, 10)
    err = m.run("answer", 1, "--close-chat", "many chapters")[2]
    assert "10 messages" in err and "--pieces" in err and "--share" in err
    _chat(m, 2)
    assert "--pieces" not in m.run("answer", 1, "--close-chat", "short")[2]


def test_the_judging_options_go_only_with_close_chat(m):
    code, _, err = m.run("answer", 1, "--purpose", "p", "--share", "50", "hello")
    assert code == 2 and "go with --close-chat" in err and m.buffers() == []


def test_answer_takes_wait_room_or_despite_load_not_both(m):
    code, _, err = m.run("answer", 1, "--purpose", "p", "--wait-room", "--despite-load", "hello")
    assert code == 2 and "not allowed with" in err and m.buffers() == []
