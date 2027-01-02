"""Reviews the owner lets go past the followers' pace line (overline.py), and nothing else."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import datetime
import json
import time

import pytest

import cli
import logrec
import overline
import usage
from cli_harness import _env, m  # noqa: F401  (fixtures)

WORDS = "reviews may go over"


@pytest.fixture
def week(m, monkeypatch, tmp_path):
    """Sets the usage: day 4, 8% over the pace line, unless a test says otherwise."""
    cache = tmp_path / "usage.json"
    monkeypatch.setattr(usage, "cache_path", lambda: cache)
    monkeypatch.setattr(usage, "snooze_path", lambda: tmp_path / "snooze")
    said = tmp_path / "said.py"
    codes = {WORDS: 0, "from the wall": 3}
    said.write_text(f"import sys\nsys.exit({codes}.get(sys.argv[1], 1))")
    monkeypatch.setattr(overline, "SAID", said)

    def put(used=55.5, five=5.0):
        reset = datetime.datetime.fromtimestamp(time.time() + 3.5 * 86400, datetime.UTC)
        cache.write_text(json.dumps({"usage": {
            "seven_day": {"utilization": used, "resets_at": reset.isoformat()},
            "five_hour": {"utilization": five}}}))
    put()
    return put


def _allow(m, repo=None, of="App", hours=5, words=WORDS, most="4"):
    until = time.strftime(overline.WHEN, time.localtime(time.time() + hours * 3600))
    return m.run("over-line", "--repo", str(repo or m.root), "--of", of, "--until", until,
                 "--words", words, "--most", most)


def _review(m, n=1, of="App", *more):
    return m.run("log-route", "claude-subagent", f"review {n}, opus", "a gate", "--why", "design",
                 "--outcome", "started", "--model", "opus", "--review", f"{of}#{n}", *more)


def _plain(m):
    return m.run("log-route", "claude-subagent", "a survey, opus", "wide read", "--why", "design",
                 "--outcome", "started", "--model", "opus")


def _elsewhere(n):
    for i in range(n):
        logrec.write(cli.LOG, {"repo": f"/src/other{i}", "task_id": f"o{i}", "summary": "s",
                               "reason": "r", "route": "claude-subagent", "outcome": "started"})


def test_reviews_start_over_the_line_and_nothing_else_does(m, week):
    assert _review(m)[0] == 1 and m.log() == []  # no allowance yet
    assert _allow(m)[0] == 0
    code, _, err = _plain(m)
    assert code == 1 and "over the line" in err
    assert _review(m, 9, "Other")[0] == 1  # another project's
    for n in range(4):
        assert _review(m, n)[0] == 0
    row = m.log()[-1]
    assert row["review"] == "App#3" and row["over_line"] is True
    code, _, err = _review(m, 5)
    assert code == 1 and "4 followers of this chat are open" in err and len(m.log()) == 4


def test_only_the_chat_it_was_given_to(m, week, tmp_path):
    (tmp_path / "app" / ".git").mkdir(parents=True)
    assert _allow(m, tmp_path / "app")[0] == 0
    assert _review(m)[0] == 1 and m.log() == []
    out = m.run("followers")[1]
    assert "Reviews of App by the app chat may go over the pace line" in out
    assert "changes nothing here" in out and "may start now" not in out


def test_the_5_hour_window_holds_reviews_back(m, week):
    _allow(m)
    week(five=92)
    code, _, err = _review(m)
    assert code == 1 and "5-hour usage 92% allows 0 followers at once" in err
    week(five=50)  # room for 2 in all
    _elsewhere(1)
    assert _review(m, 1)[0] == 0 and _review(m, 2)[0] == 1


def test_reviews_stop_under_the_line_of_her_own_prompts(m, week, monkeypatch):
    _allow(m)
    week(used=58.2)  # her line is at 61.1% on day 3.5
    assert "reviews stop at 58.1%, 3% under the line of Wai's own prompts" in _review(m)[2]
    monkeypatch.setattr(usage, "STALE_S", -1)
    assert "minutes old" in _review(m)[2] and m.log() == []


def test_a_review_over_the_line_takes_no_slot_of_the_switch(m, week):
    _allow(m)
    week(used=44.0)  # 3.5% under the line: one follower at once
    assert _review(m, 1)[0] == 0 and _review(m, 2)[0] == 0
    out = m.run("followers")[1]
    assert "1 more may start now (up to 1 at once; none open)" in out
    week(used=30.0, five=50)  # the window has room for 2, and both are reviews
    assert _plain(m)[0] == 1


def test_an_ordinary_follower_of_the_chat_counts_to_its_4(m, week):
    week(used=44.0)
    assert _plain(m)[0] == 0
    _allow(m, most="2")
    assert _review(m, 1)[0] == 0 and _review(m, 2)[0] == 1


def test_followers_says_how_to_start_one(m, week):
    _allow(m)
    _, out, _ = m.run("followers")
    assert out.startswith("Reviews of App may go over the followers' pace line until ")
    assert "4 more may start now" in out and "--review App#<number>" in out


def test_it_ends_by_itself_and_by_command(m, week, monkeypatch):
    _allow(m, hours=1)
    assert overline.allowed(time.time() + 3601) is None and overline.allowed()
    assert m.run("over-line", "--end")[0] == 0
    assert overline.allowed() is None and _review(m)[0] == 1
    assert "no review may go over" in m.run("over-line")[1]


def test_it_takes_her_own_words(m, week):
    for words in ("she never said this", "from the wall"):
        code, _, err = _allow(m, words=words)
        assert code == 2 and "did not type these words" in err
    assert overline.allowed() is None


@pytest.mark.parametrize("more", [{"hours": 200}, {"hours": -1}, {"most": "5"}, {"most": "0"},
                                  {"of": "a b"}, {"repo": "/nowhere"}])
def test_the_limits_of_an_allowance(m, week, more):
    assert _allow(m, **more)[0] == 2 and overline.allowed() is None


def test_a_start_without_a_model_or_with_a_bare_number_is_refused(m, week):
    _allow(m)
    args = ["log-route", "claude-subagent", "r", "w", "--outcome", "started", "--review"]
    assert "--model" in m.run(*args, "App#1")[2]
    assert "NAME#NUMBER" in m.run(*args, "12", "--model", "opus")[2] and m.log() == []


def test_the_envoy_may_run_it(m, week, monkeypatch, tmp_path):
    monkeypatch.setattr(cli.ceo, "is_root", lambda folder: True)
    assert _allow(m)[0] == 0 and m.run("over-line", "--end")[0] == 0
    assert m.run("log-correct", "x", "y")[0] == 2
