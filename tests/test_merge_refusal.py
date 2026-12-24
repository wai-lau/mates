"""The refusal `mates merge` gives when the lead has not read the diff of the checked snapshot: it
says what changed since the check and names the commands to run, in order (the retro for
2026-12-23: a lead ran merge three times in 15 seconds after "run mates diff first")."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import cli
from cli_harness import _env, _checked_and_diffed, m  # noqa: F401  (fixtures)


def _checked(m):
    m.send()
    (m.wt / "a.txt").write_text("b\n")
    assert m.run("check", 1, "--", "true")[0] == 0


def _refused(m):
    code, _, err = m.run("merge", 1)
    assert code != 0 and m.task() is not None
    return err


def test_no_diff_yet(m):
    _checked(m)
    err = _refused(m)
    assert "run mates diff 1 first, then mates merge 1" in err
    assert "Nothing changed since the check" in err and "older snapshot" not in err


def test_a_file_changed_after_the_check_is_named_with_the_order_to_run(m):
    _checked(m)
    (m.wt / "report.txt").write_text("written after the check\n")
    err = _refused(m)
    assert "changed since the check (report.txt)" in err
    assert "mates check 1, mates diff 1, mates merge 1" in err


def test_a_diff_already_read_on_the_new_files_only_needs_the_check(m):
    _checked(m)
    (m.wt / "report.txt").write_text("written after the check\n")
    assert m.run("diff", 1)[0] == 0
    err = _refused(m)
    assert "changed since the check (report.txt)" in err
    assert "Run, in this order: mates check 1, mates merge 1" in err
    assert m.run("check", 1, "--", "true")[0] == 0  # the commands it names do work
    assert m.run("merge", 1)[0] == 0


def test_unread_parts_are_named(m, monkeypatch):
    monkeypatch.setattr(cli, "DIFF_PART_CHARS", 60)
    _checked(m)
    assert m.run("diff", 1)[0] == 0
    total = m.task()["diff_parts"]["total"]
    assert total > 1
    err = _refused(m)
    assert "mates diff 1 --part 2" in err and "--part 1" not in err
    assert f"has {total} parts" in err


def test_a_diff_of_an_older_snapshot_is_told_apart(m):
    _checked(m)
    assert m.run("diff", 1)[0] == 0
    old = m.task()["diffed_tree"]
    (m.wt / "a.txt").write_text("c\n")
    assert m.run("check", 1, "--", "true")[0] == 0
    err = _refused(m)
    assert f"older snapshot, {old[:12]}" in err and "run mates diff 1 first" in err


def test_a_merge_after_check_and_diff_still_goes_through(m):
    m.send()
    _checked_and_diffed(m)
    assert m.run("merge", 1)[0] == 0
