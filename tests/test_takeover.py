"""A fix the lead makes to a Qwen task after merging it: the merged row says so, and a self row
right after a merge must say whether it is one (the retro for 2026-12-23)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import json
import time

import pytest

import cli
import takeover
from cli_harness import _checked_and_diffed, _env, m  # noqa: F401  (fixtures)

SELF = ("log-route", "claude-self", "moved a closing quote", "after the merge", "--why", "few-line")


@pytest.fixture
def merged(m):
    """A Qwen task just merged: its id."""
    m.send()
    tid = m.task()["id"]
    _checked_and_diffed(m)
    assert m.run("merge", 1)[0] == 0
    return tid


def _row(m, tid):
    return next(r for r in m.log() if r["task_id"] == tid)


def _age(m, s):
    """Every logged row `s` seconds older."""
    rows = m.log(started=True)
    for r in rows:
        r["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - s))
    cli.LOG.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_a_self_row_right_after_a_merge_must_say_what_it_is(m, merged):
    before = m.log()
    code, _, err = m.run(*SELF)
    assert code != 0 and m.log() == before
    assert f"--for {merged} --share P" in err and "--for none" in err


def test_a_fix_goes_back_into_the_merged_row(m, merged):
    assert (_row(m, merged)["outcome"], _row(m, merged)["qwen_share"]) == ("accepted", 100)
    others = len(m.log())
    code, out, err = m.run(*SELF, "--for", merged, "--share", 90)
    assert code == 0, err
    row = _row(m, merged)
    assert (row["outcome"], row["qwen_share"]) == ("accepted-with-fixes", 90)
    assert row["cause"] == "fixed by the lead after the merge" and "share 90" in out
    assert m.log()[-1]["for_task"] == merged and len(m.log()) == others + 1
    assert m.run(*SELF[:2], "second fix", *SELF[3:], "--for", merged, "--share", 80)[0] == 0
    assert _row(m, merged)["qwen_share"] == 80


def test_a_fix_without_a_share_is_refused(m, merged):
    before = m.log()
    code, _, err = m.run(*SELF, "--for", merged)
    assert code != 0 and "--share P" in err and m.log() == before


def test_other_work_right_after_a_merge(m, merged):
    assert m.run(*SELF, "--for", "none")[0] == 0
    assert "for_task" not in m.log()[-1] and _row(m, merged)["outcome"] == "accepted"
    assert m.run(*SELF[:2], "more", *SELF[3:])[0] == 0  # asked once per merge


def test_a_self_row_a_minute_later_is_not_asked(m, merged):
    _age(m, takeover.ASK_S + 1)
    assert m.run(*SELF)[0] == 0


@pytest.mark.parametrize("extra", [("--share", 50), ("--for", "nosuch", "--share", 50)])
def test_a_share_needs_a_merged_task(m, extra):
    code, _, err = m.run(*SELF, *extra)
    assert code != 0 and "--share goes with --for" in err and m.log() == []


def test_a_share_is_a_percentage(m, merged):
    assert m.run(*SELF, "--for", merged, "--share", 101)[0] != 0
    assert _row(m, merged)["qwen_share"] == 100


def test_none_does_not_get_past_an_open_start(m):
    """--for none answers only the merge question, not the started-and-not-closed one."""
    assert m.run(*SELF, "--outcome", "started")[0] == 0
    assert m.run(*SELF, "--for", "none")[0] != 0
