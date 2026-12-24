"""Guard flags that fired on nearly every prose task on 2026-12-23: `owner-quote` on the owner's
name alone (a character has it), `unnamed-file` on a report the lead's own tool writes. Real
credits, and every other flag, still fire."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import time

import pytest

import guard
from cli_harness import _checked_and_diffed, _env, m  # noqa: F401  (fixtures)
from test_guard import d

BARE = ['Wai set the mug down. "Nice," Kate said.',
        '"Come in," Kate called, and Wai came in.',
        "It was Wai's turn to read the 'closed' sign.",
        'She looked at Wai. "Two more minutes."']
CREDITED = ['Wai said "ship it"', 'Wai has now asked for "one button"', "Wai wants 'fewer words'",
            '"ship it" (Wai)', '"ship it" (chat, Wai)', '"ship it" — Wai', '"ship it", Wai',
            'Wai (in chat): "ship it"', '- Wai, by message: "ship it"', 'per Wai, "no menus"',
            'as asked by Wai, "no menus"', "Wai's own words were 'no menus'",
            "Wai's rule is 'no menus'",
            '"no menus" was approved', "The owner prefers 'no menus'", 'Decided: "no menus"',
            '2026-12-01, Wai, "no menus"', 'WAI TOLD the lead "no menus"']


@pytest.mark.parametrize("line", BARE)
def test_the_name_alone_beside_a_quote_is_no_credit(line):
    diff = d("scenes/a.md", [line])
    assert guard.guard_flags(diff, ["scenes/a.md"]) == [] and guard.owner_quote_lines(diff) == []


@pytest.mark.parametrize("line", CREDITED)
def test_every_way_to_credit_the_owner_still_flags(line):
    diff = d("docs/a.md", [line])
    assert guard.guard_flags(diff, ["docs/a.md"]) == ["owner-quote:docs/a.md"]
    assert guard.owner_quote_lines(diff) == [("docs/a.md", line)]


def test_a_hostile_line_is_read_quickly():
    t = time.monotonic()
    for line in ("wai " * 40000, "wai" + " " * 100000 + '"x"', '"' + "wai, " * 40000,
                 "'x' wai " + "a " * 60000, '" - ' * 40000 + "wai"):
        guard.quotes_owner(line + ' "x"')
    assert time.monotonic() - t < 5


@pytest.fixture
def listed(tmp_path):
    def write(*lines):
        (tmp_path / ".mates").mkdir(exist_ok=True)
        (tmp_path / ".mates" / "generated").write_text("\n".join(lines) + "\n")
        return guard.generated_patterns(tmp_path)
    return write


def _flags(path, patterns, added=("ok",)):
    return guard.guard_flags(d(path, list(added)), ["scenes/a.md"], generated=patterns)


def test_a_listed_report_is_not_an_unnamed_file(listed):
    pats = listed("# written by our linter", "reviews/*-lint.txt  # one per scene")
    assert pats == ["reviews/*-lint.txt"]
    assert _flags("reviews/09a-lint.txt", pats) == []
    for other in ("reviews/notes.txt", "reviews/x/09a-lint.txt", "09a-lint.txt"):
        assert _flags(other, pats) == [f"unnamed-file:{other}"]
    # a pattern for a file never covers a folder of that name
    assert _flags("out-1/evil.sh", listed("out-*")) == ["unnamed-file:out-1/evil.sh"]


def test_a_listed_file_that_raises_another_flag_keeps_both(listed):
    pats = listed("*.json", "tests/test_*.py", ".github/ci-*.yml")
    for path, kind in (("package.json", "runtime-input"), ("tests/test_a.py", "test-file")):
        assert _flags(path, pats) == [f"{kind}:{path}", f"unnamed-file:{path}"]
    assert "unnamed-file:.github/ci-x.yml" in _flags(".github/ci-x.yml", pats)
    assert _flags("report.json", pats, ['Wai said "fine"']) == \
        ["owner-quote:report.json", "unnamed-file:report.json"]


def test_a_pattern_that_covers_any_file_is_passed_over(listed):
    assert listed("*", "reviews/*", "**/*", "reviews/[a-z]*", "reviews/?*", "", "  # note") == []


def test_no_list_changes_nothing(tmp_path):
    assert guard.generated_patterns(tmp_path) == []
    assert _flags("reviews/09a-lint.txt", []) == ["unnamed-file:reviews/09a-lint.txt"]


def test_the_list_is_read_from_the_leads_checkout_not_qwens(m):
    m.send()
    (m.wt / "r-lint.txt").write_text("0 warnings\n")
    (m.wt / ".mates").mkdir(exist_ok=True)
    (m.wt / ".mates" / "generated").write_text("*-lint.txt\n")
    _checked_and_diffed(m)
    assert "unnamed-file:r-lint.txt" in m.task()["flags"]
    (m.root / ".mates").mkdir(exist_ok=True)
    (m.root / ".mates" / "generated").write_text("*-lint.txt\n")
    assert m.run("diff", 1)[0] == 0
    assert "unnamed-file:r-lint.txt" not in m.task()["flags"]
