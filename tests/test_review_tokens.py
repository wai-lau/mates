"""The token count of a review that ran as a process of its own, read when its row is closed
(reviewtokens.py)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import time

import pytest

import cli
import logrec
from cli_harness import _env, m  # noqa: F401  (fixtures)

OLD, NEW = "a1" * 20, "b2" * 20


@pytest.fixture
def review(m, monkeypatch, tmp_path):
    """Writes one review's transcript: its pull request, commit, age and last request's size."""
    monkeypatch.setattr(cli.session, "PROJECTS_DIR", tmp_path / "projects")
    made = []

    def write(number=7, sha=NEW, ago=300, tokens=1000, project="App", said=None):
        def line(kind, at, message):
            stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - at))
            return json.dumps({"type": kind, "timestamp": stamp, "message": message})
        d = tmp_path / "projects" / f"-tmp-pr-review-{len(made)}-src"
        d.mkdir(parents=True)
        made.append(d)
        ask = said or (f"You are a reviewer. Review pull request o/{project}#{number} at head "
                       f"commit {sha} before it leaves draft.")
        reply = {"input_tokens": 2, "cache_creation_input_tokens": 100,
                 "cache_read_input_tokens": tokens - 152, "output_tokens": 50}
        (d / "x.jsonl").write_text("\n".join([
            json.dumps({"type": "queue-operation"}), line("user", ago, {"content": ask}),
            line("assistant", ago - 20, {"usage": {"input_tokens": 5}}),
            line("assistant", ago - 120, {"usage": reply}), '{"type": "assis']))
    return write


def _close(m, start="stamp review #7, opus", end="stamp #7: findings", *extra, ago=310, **row):
    """Close a follower started `ago` seconds ago; (its close row, stderr)."""
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))
    logrec.write(cli.LOG, {"repo": str(m.root), "task_id": "s1", "summary": start, "reason": "r",
                           "route": "claude-subagent", "outcome": "started", "ts": ts, **row})
    code, _, err = m.run("log-route", "claude-subagent", end, "r", "--for", "s1", "--checked",
                         "read it", *extra)
    assert code == 0, err
    return m.log()[-1], err


def test_a_close_without_a_count_reads_it(m, review):
    review(tokens=123456)
    row, err = _close(m)
    assert row["worker_tokens"] == 123456 and row["worker_wall_s"] == 120
    assert "read from the review's own transcript" in err and "unmeasured" not in err


def test_it_takes_the_place_of_a_reason(m, review):
    review()
    row, _ = _close(m, "review #7", "review #7 ok", "--tokens-why", "it has no notice")
    assert row["worker_tokens"] == 1000 and "tokens_why" not in row


def test_a_count_that_is_given_stands(m, review):
    review()
    assert _close(m, "review #7", "review #7 ok", "--worker-tokens", "55")[0]["worker_tokens"] == 55


@pytest.mark.parametrize("other", [
    {"number": 8}, {"ago": 900}, {"said": "Summarize pull request 7"}])
def test_no_match_is_no_guess(m, review, other):
    review(**other)
    assert _close(m)[0]["worker_tokens"] == "unmeasured"


def test_another_projects_pull_request_of_that_number_is_not_it(m, review):
    review(project="Other")
    assert _close(m, "review App#7", "review done")[0]["worker_tokens"] == "unmeasured"


def test_the_row_that_names_its_review_finds_it(m, review):
    review()
    row, _ = _close(m, "second look, opus", "second look: clean", review="App#7")
    assert row["worker_tokens"] == 1000


def test_of_two_runs_it_takes_the_last_and_the_commit_named_first(m, review):
    review(sha=OLD, ago=200, tokens=2000)
    review(ago=300, tokens=3000)
    assert _close(m)[0]["worker_tokens"] == 2000
    cli.LOG.unlink()
    assert _close(m, f"stamp review #7 at {NEW[:9]}")[0]["worker_tokens"] == 3000


def test_work_that_is_no_review_is_left_alone(m, review):
    review()
    assert _close(m, "fix #7, opus", "fixed #7")[0]["worker_tokens"] == "unmeasured"
