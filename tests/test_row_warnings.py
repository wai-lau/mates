"""What the retro for 2026-12-29 asked of log-route: repos marked as using no Qwen, and its lines
about unfinished rows, `owner-rule` and work kept from followers."""
import pytest

import cli  # noqa: F401  (cli first: panes and cli import each other)
import loadguard
import usage
from cli_harness import Mates, _env  # noqa: F401  (_env is an autouse fixture)

FIRST = {"on": True, "day": 7, "followers": 99, "claude_first": True, "endgame": True}


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


def _usage(monkeypatch, h):
    monkeypatch.setattr(usage, "read", lambda *a, **k: dict(h))


def _never(monkeypatch, tmp_path, *repos):
    f = tmp_path / "qwen-never"
    f.write_text("# a note\n" + "".join(f"{r}\n" for r in repos))
    monkeypatch.setattr(loadguard, "QWEN_NEVER", f)


def _own(m, summary="parser fixed", reason="r", why="design", checked="pytest: 12 passed", *extra):
    """Log a row of the lead's own work; returns its stderr."""
    code, _, err = m.run("log-route", "claude-self", summary, reason, "--why", why,
                         "--checked", checked, *extra)
    assert code == 0
    return err


# --- repos that use no Qwen ----------------------------------------------------------------

def test_a_marked_repo_says_so_on_the_leads_rows(m, monkeypatch, tmp_path):
    _never(monkeypatch, tmp_path, m.root)
    _own(m)
    assert m.log()[-1]["no_qwen"] is True and m.log()[-1]["why"] == "design"
    m.run("log-route", "claude-subagent", "back", "r", "--checked", "pytest")
    assert m.log()[-1]["no_qwen"] is True


def test_other_repos_and_a_missing_list_say_nothing(m, monkeypatch, tmp_path):
    _never(monkeypatch, tmp_path, tmp_path / "other")
    _own(m)
    monkeypatch.setattr(loadguard, "QWEN_NEVER", tmp_path / "none")
    _own(m, "another")
    assert not any("no_qwen" in r for r in m.log())


def test_owner_rule_is_explained_where_the_repo_is_not_marked(m, monkeypatch, tmp_path):
    _never(monkeypatch, tmp_path)
    err = _own(m, why="owner-rule")
    assert "allows no Qwen for this work" in err and str(loadguard.QWEN_NEVER) in err
    assert "allows no Qwen" not in _own(m, "two", why="design")
    _never(monkeypatch, tmp_path, m.root)
    assert "allows no Qwen" not in _own(m, "three", why="owner-rule")


def test_a_marked_repo_gets_no_hint_to_give_tests_to_qwen(m, monkeypatch, tmp_path):
    _usage(monkeypatch, {"on": False, "day": 3, "followers": 0})
    _never(monkeypatch, tmp_path)
    assert "Qwen can write the tests" in _own(m, "wrote 12 tests")
    _never(monkeypatch, tmp_path, m.root)
    assert "Qwen can write the tests" not in _own(m, "wrote 14 tests")


# --- accepted rows that are not finished ---------------------------------------------------

@pytest.mark.parametrize("text", ["limits built, then dropped on her word before going live",
                                  "fix built, unpushed; withdrawn", "given up after two tries",
                                  "reverted as the premise was wrong"])
def test_an_accepted_row_for_dropped_work_names_the_outcome_that_fits(m, text):
    err = _own(m, text)
    assert "--outcome withdrawn" in err and m.log()[-1]["task_id"] in err
    assert "--outcome withdrawn" not in _own(m, text + " 2", "r", "design", "x", "--outcome",
                                             "withdrawn")


def test_a_check_still_out_is_seen_in_the_summary_and_the_check(m):
    assert "checks have finished" in _own(m, "marks measured", checked="duo 21/21; boxes pending")
    assert "checks have finished" in _own(m, "one fix, review pending")


@pytest.mark.parametrize("text", ["8 fork patches dropped, 2 kept", "3 dropped as upstream",
                                  "one dropped comment restored",
                                  "no pending migrations", "queue shows 0 pending",
                                  "cards dropped by the filter are shown",
                                  "suite 346 passed; none pending"])
def test_ordinary_words_do_not_warn(m, text):
    err = _own(m, text, checked=text)
    assert "withdrawn" not in err and "checks have finished" not in err


# --- work kept while Claude comes first ----------------------------------------------------

def test_own_work_with_free_slots_while_claude_comes_first_is_asked_about(m, monkeypatch):
    _usage(monkeypatch, FIRST)
    err = _own(m)
    assert "why no follower did this piece" in err and m.log()[-1]["task_id"] in err


def test_it_is_not_asked_when_the_reason_says_or_no_follower_could(m, monkeypatch):
    _usage(monkeypatch, FIRST)
    assert "no follower did" not in _own(m, "a", "live device: no follower can press its keys")
    assert "no follower did" not in _own(m, "b", why="look-only")
    assert "no follower did" not in m.run("log-route", "claude-self", "c", "r", "--for", "abc")[2]
    assert "no follower did" not in m.run("log-route", "claude-subagent", "d", "r")[2]
    _usage(monkeypatch, {**FIRST, "claude_first": False})
    assert "no follower did" not in _own(m, "e")
    _usage(monkeypatch, {**FIRST, "followers": 0})
    assert "no follower did" not in _own(m, "f")


# --- checks that still run (the retro for 2027-01-01) ---------------------------------------

@pytest.mark.parametrize("checked", [
    "guards red; full downloads+jobs run in progress", "8 guards red; cloud suites running",
    "0 differences; box session_01AbC running", "suites running locally", "tests are still running",
    "19 lines read by hand; retakes running"])
def test_a_check_that_still_runs_is_told(m, checked):
    assert "checks have finished" in _own(m, checked=checked)


@pytest.mark.parametrize("said", [
    "running number before a name; suites pass", "turn 47, read from the running game",
    "writes not tested (game running)", "a test running number 4 first"])
def test_other_things_that_run_are_not(m, said):
    assert "checks have finished" not in _own(m, checked=said)


def test_a_check_still_to_come_is_told_on_the_leads_own_row(m):
    assert "still to come" in _own(m, checked="52 pass; the live turn to be confirmed")
    assert "still to come" not in _own(m, checked="52 pass; the live turn was seen")
