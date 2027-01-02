"""The words `log-route --boxes` takes for a cloud box (boxends.py), and what its refusal says."""

# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import cli  # noqa: F401  (first: the command modules import it back)
import pytest
from ceo_world import _env, _run, w  # noqa: F401  (fixtures)
from test_boxends import A, B, _row, two  # noqa: F401  (fixture)
from test_cloud import box  # noqa: F401  (fixture)


@pytest.mark.parametrize("word", ["none", "None", " none "])
def test_none_says_that_the_row_rests_on_no_box(two, capsys, word):
    code, row, err = _row(capsys, "--boxes", word, summary="tuned; boxes pending")
    assert code == 0 and not row.get("boxes") and "--boxes" not in err, err


def test_none_beside_a_box_is_an_unknown_name(two, capsys):
    code, row, err = _row(capsys, "--boxes", "aaaaaa,none")
    assert code == 2 and "no box 'none'" in err and row == {}


@pytest.mark.parametrize("word", ["Old Rule", "old rule", "OLD RULE"])
def test_a_label_counts_in_any_case(two, capsys, word):
    two.rows[0]["label"] = "Old rule"
    two.keep()
    assert _row(capsys, "--boxes", word)[1]["boxes"] == [A]


def test_the_name_claude_gave_counts_when_one_box_has_it(two, capsys):
    two.rows[1]["name"] = "Build of the site"
    two.keep()
    assert _row(capsys, "--boxes", "build of the site")[1]["boxes"] == [B]


def test_a_label_comes_before_the_same_name_of_another_box(two, capsys):
    two.rows[0]["label"], two.rows[1]["name"] = "site", "site"
    two.keep()
    assert _row(capsys, "--boxes", "site")[1]["boxes"] == [A]


LONG = "game fix/old-rule 12ab34cd suites: balance release shop sa..."  # cut at 60 to fit


@pytest.mark.parametrize("word", [
    "game fix/old-rule", "old-rule 12AB34", "12ab34cd", "fix/old-rule 12...", LONG, LONG[:-3],
    "game fix/old-rule 12ab34cd suites: balance release shop saves and more"])
def test_a_part_of_one_label_names_its_box(two, capsys, word):
    two.rows[0]["label"], two.rows[1]["label"] = LONG, "game fix/new-rule 99ff suites"
    two.keep()
    code, row, err = _row(capsys, "--boxes", word)
    assert code == 0 and row["boxes"] == [A], err
    assert word == LONG or repr(LONG) in err  # it says which one it took


def test_a_part_of_a_shared_label_names_the_batch(two, capsys):
    two.rows[0]["label"] = two.rows[1]["label"] = "seeds of the shop"
    two.keep()
    assert sorted(_row(capsys, "--boxes", "of the shop")[1]["boxes"]) == [A, B]


def test_a_part_of_two_labels_is_refused_with_both_in_full(two, capsys):
    two.rows[0]["label"], two.rows[1]["label"] = LONG, "game fix/new-rule 99ff suites"
    two.keep()
    code, row, err = _row(capsys, "--boxes", "game fix/")
    assert code == 2 and row == {} and LONG in err and "game fix/new-rule 99ff suites" in err, err


@pytest.mark.parametrize("word", ["gam", "...", "shop sauce"])
def test_too_short_or_another_word_names_nothing(two, capsys, word):
    two.rows[0]["label"] = LONG
    two.keep()
    code, row, err = _row(capsys, "--boxes", word)
    assert code == 2 and row == {} and "no box" in err


def test_a_name_that_two_boxes_have_is_refused_with_the_ends_of_both(two, capsys):
    code, row, err = _row(capsys, "--boxes", "Sims")
    assert code == 2 and row == {} and "2 boxes are called 'Sims'" in err, err
    assert "aaaaaa" in err and "bbbbbb" in err


def test_a_name_that_two_boxes_have_is_not_taken_for_a_part_of_a_label(two, capsys):
    two.rows[0]["label"] = "Sims of the shop"
    two.keep()
    code, row, err = _row(capsys, "--boxes", "Sims")
    assert code == 2 and row == {} and "2 boxes are called" in err, err


def test_a_refusal_names_the_three_newest_boxes(two, capsys):
    two.rows[1]["label"] = "seed two"
    more = [{**two.rows[0], "id": f"session_01CCCCCCCCcccc{n:02}", "at": two.rows[0]["at"] - n,
             "name": f"Run {n}"} for n in (30, 20, 10)]
    two.rows[:] = more + two.rows  # the file is oldest first
    two.keep()
    code, row, err = _row(capsys, "--boxes", "nope")
    assert code == 2 and row == {} and "no box 'nope'" in err
    assert "newest first: bbbbbb (seed two), aaaaaa (Sims), cccc10 (Run 10)" in err, err
    assert "cccc20" not in err


def test_with_no_box_at_all_the_refusal_says_so(two, capsys):
    two.rows.clear()
    two.keep()
    code, _, err = _row(capsys, "--boxes", "nope")
    assert code == 2 and "no box 'nope'" in err and "newest first" not in err


def test_a_box_without_a_name_yet_can_be_listed(two, capsys):
    two.rows[1].pop("name")
    two.keep()
    assert "newest first: bbbbbb, aaaaaa (Sims)" in _row(capsys, "--boxes", "nope")[2]
