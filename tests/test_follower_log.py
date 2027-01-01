"""Follower rows beyond one start and one close (the retro for 2026-12-22): tokens added to a
logged close, a resumed run's own start, closes that do not fit, and starts long finished."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import threading
import time

import pytest

import cli
import followerlog
import logrec
from cli_harness import _env, m  # noqa: F401  (fixtures)
from test_follower_counts import _started_id, four  # noqa: F401  (four is a fixture)

START = ("log-route", "claude-subagent", "task", "r", "--why", "load", "--outcome", "started")


def _close(m, tid, summary="task, haiku", *extra):
    return m.run("log-route", "claude-subagent", summary, "r", "--for", tid, "--checked", "suite",
                 *extra)


def _old(repo, tid, hours):
    logrec.write(cli.LOG, {
        "repo": repo, "task_id": tid, "summary": "s", "reason": "r", "route": "claude-subagent",
        "outcome": "started",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours * 3600))})


@pytest.mark.parametrize("by", ["start", "close"])
def test_tokens_go_into_the_close_already_logged(m, four, by):
    tid = _started_id(m)
    _close(m, tid, "task, haiku", "--tokens-why", "no notice yet")
    before = m.log()
    code, out, err = m.run("log-tokens", tid if by == "start" else before[-1]["task_id"], 70000)
    assert code == 0, err
    after = m.log()
    assert len(after) == len(before) and after[:-1] == before[:-1]
    assert after[-1]["worker_tokens"] == 70000 and "tokens_why" not in after[-1]
    assert after[-1]["ts"] == before[-1]["ts"]
    code, _, err = m.run("log-tokens", tid, 5)
    assert code != 0 and "already has 70000" in err and m.log() == after


def test_a_wrong_count_is_replaced_with_a_reason_and_later_runs_follow(m, four):
    """90,000 entered before the notice was really 157,286, and a resumed run built on it
    (2026-12-31)."""
    first = _started_id(m)
    _close(m, first, "task, haiku", "--worker-tokens", 90000)
    for n in (200000, 260000):
        m.run(*START, "--resumes", first)
        _close(m, m.log()[-1]["task_id"], "task, haiku", "--worker-tokens", n)
    before = m.log()
    code, _, err = m.run("log-tokens", first, 157286)
    assert code != 0 and "--why" in err and m.log() == before
    code, out, err = m.run("log-tokens", first, 157286, "--why", "typed before\nthe notice")
    assert code == 0, err
    after = m.log()
    one, two, three = (r for r in after if r.get("for_task") and r["outcome"] == "accepted")
    assert one["worker_tokens"] == 157286
    assert one["correction"] == "worker_tokens was 90000: typed before the notice"
    assert two["tokens_before"] == 157286 and two["task_id"] in out
    assert two["worker_tokens"] == three["tokens_before"] == 200000
    changed = [a["task_id"] for a, b in zip(after, before, strict=True) if a != b]
    assert changed == [one["task_id"], two["task_id"]]


def test_a_count_that_comes_late_reaches_the_resumed_run(m, four):
    first = _started_id(m)
    _close(m, first, "task, haiku", "--tokens-why", "no notice yet")
    m.run(*START, "--resumes", first)
    _close(m, m.log()[-1]["task_id"], "task, haiku", "--worker-tokens", 200000)
    assert "tokens_before" not in m.log()[-1]
    assert m.run("log-tokens", first, 150000)[0] == 0
    assert m.log()[-1]["tokens_before"] == 150000 and "correction" not in m.log()[-1]


def test_tokens_need_a_close_and_a_real_count(m, four):
    tid = _started_id(m)
    before = m.log()
    code, _, err = m.run("log-tokens", tid, 5)
    assert code != 0 and "no follower close" in err
    assert m.run("log-tokens", tid, 0)[0] != 0 and m.log() == before


def test_amend_keeps_other_lines_and_loses_no_append(tmp_path):
    log = tmp_path / "log.jsonl"
    row = {"repo": "/r", "summary": "s", "route": "claude-self", "reason": "r",
           "outcome": "accepted"}
    logrec.write(log, row | {"task_id": "first"})
    with open(log, "a") as f:
        f.write("not json\n")

    def add(k):
        for i in range(40):
            logrec.write(log, row | {"task_id": f"{k}-{i}"})
    threads = [threading.Thread(target=add, args=(k,)) for k in range(3)]
    for t in threads:
        t.start()
    for i in range(1, 30):
        logrec.amend(log, lambda rows: rows[0], {"worker_tokens": i})
    for t in threads:
        t.join()
    lines = log.read_text().splitlines()
    assert len(lines) == 122 and lines[1] == "not json"
    assert json.loads(lines[0])["worker_tokens"] == 29
    assert not list(tmp_path.glob("*.tmp"))


def test_a_start_closes_once(m, four):
    tid = _started_id(m)
    assert _close(m, tid)[0] == 0
    before = m.log()
    code, _, err = _close(m, tid, "task again")
    assert code != 0 and m.log() == before
    assert f"mates log-tokens {tid}" in err and f"--resumes {tid}" in err


def test_a_resumed_run_gets_its_own_start(m, four):
    tid = _started_id(m)
    code, _, err = m.run(*START, "--resumes", tid)
    assert code != 0 and "still open" in err
    _close(m, tid)
    assert m.run(*START, "--resumes", tid)[0] == 0
    row = m.log()[-1]
    assert row["resumes"] == tid and row["model"] == "haiku"  # the first run's model
    assert "4 at once; 1 open" in m.run("followers")[1]  # it holds a slot
    assert _close(m, row["task_id"])[0] == 0


def test_a_resume_with_no_work_logged_since_the_close_asks_for_the_rework(m, four):
    """On 2026-12-24 a lead reworked two fixes between a review and its re-review: no row."""
    tid = _started_id(m)
    _close(m, tid)
    code, _, err = m.run(*START, "--resumes", tid)
    assert code == 0 and f"nothing is logged since follower {tid} closed" in err
    again = m.log()[-1]["task_id"]
    _close(m, again)
    assert m.run("log-route", "claude-self", "reworked it", "r", "--why", "few-line")[0] == 0
    code, _, err = m.run(*START, "--resumes", again)
    assert code == 0 and "nothing is logged since" not in err


def test_a_refused_resume_does_not_speak_of_its_row(m, four):
    tid = _started_id(m)
    _close(m, tid)
    for i in range(4):
        _old("/src/spire", f"new{i}", 1)
    code, _, err = m.run(*START, "--resumes", tid)
    assert code != 0 and "nothing is logged since" not in err


def test_resumes_needs_a_start_and_a_known_id(m, four):
    assert "goes with a follower start" in m.run("log-route", "claude-self", "s", "r",
                                                 "--resumes", "x")[2]
    assert "no follower start" in m.run(*START, "--model", "opus", "--resumes", "x")[2]
    assert m.log() == []


def test_a_close_for_another_task_warns(m, four):
    tid = _started_id(m)
    assert "shares no word" in _close(m, tid, "s5 posters")[2]
    tid = _started_id(m)
    assert "shares no word" not in _close(m, tid, "task merged")[2]


def test_a_full_refusal_names_starts_probably_finished(m, four):
    _old("/src/warrz", "old1", 12.5)
    for i in range(3):
        _old("/src/spire", f"new{i}", 1)
    code, _, err = m.run(*START, "--model", "haiku")
    assert code != 0 and "warrz old1 (12.5 h)" in err and "--for <id>" in err
    assert "new0 (" not in err.split("Probably finished")[1]


def test_no_stale_note_without_old_starts():
    now = time.time()
    _old("/src/spire", "a", 2.9)
    _old("/src/spire", "b", 24.1)  # holds no slot any more: closing it frees nothing
    assert followerlog.stale_starts(logrec.records(cli.LOG), now) == ""
    _old("/src/spire", "c", 23.9)
    said = followerlog.stale_starts(logrec.records(cli.LOG), now)
    assert "spire c (23.9 h)" in said and "spire b" not in said


def test_a_resumed_runs_close_keeps_the_count_it_began_with(m, four):
    """The notice counts the agent's whole context: 264k, 301k and 309k for one reviewer."""
    first = _started_id(m)
    _close(m, first, "task, haiku", "--worker-tokens", "264383")
    assert "tokens_before" not in m.log()[-1]
    for given, before in (("301155", 264383), ("309384", 301155)):
        assert m.run(*START, "--resumes", first)[0] == 0
        again = m.log()[-1]["task_id"]
        other = _started_id(m)  # another follower's count in between is not this one's
        _close(m, other, "task, haiku", "--worker-tokens", "5")
        assert "tokens_before" not in m.log()[-1]
        _close(m, again, "task", "--worker-tokens", given)
        assert (m.log()[-1]["worker_tokens"], m.log()[-1]["tokens_before"]) == (int(given), before)


def test_a_resumed_run_after_an_unmeasured_one_has_no_count_to_begin_with(m, four):
    first = _started_id(m)
    _close(m, first)
    m.run(*START, "--resumes", first)
    _close(m, m.log()[-1]["task_id"], "task", "--worker-tokens", "9")
    assert "tokens_before" not in m.log()[-1]


@pytest.mark.parametrize(("summary", "why", "first", "said"), [
    ("42 tests for the search builder", "design", False, True),
    ("three faults fixed and tests for the breaks", "no-check", False, True),
    ("42 tests for the search builder", "design", True, False),
    ("42 tests for the search builder", "visual", False, False),
    ("deployed: 1,688 tests passed", "design", False, False),
    ("the 2 tests that failed on a cloud box", "few-line", False, False)])
def test_tests_the_lead_wrote_itself_name_the_check_qwen_could_have_had(
        m, four, monkeypatch, summary, why, first, said):
    import chat
    monkeypatch.setattr(chat, "claude_first", lambda *a: first)
    row = ("log-route", "claude-self", summary, "r", "--why", why, "--checked", "suite")
    assert ("is a red check" in m.run(*row)[2]) is said
    m.run("log-route", "claude-self", "docs", "r", "--why", "owner-rule", "--checked", "x")
    assert "is a red check" not in m.run(*row)[2]
