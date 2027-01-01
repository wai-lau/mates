"""A check copies the lead's proof tests into the tests folder, and Qwen runs it: those copies are
no change of Qwen's, so they raise no test-file and unnamed-file flags (the retro for 2026-12-31:
all four tasks of a day carried a pair for each)."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import os

import pytest

from cli_harness import _env, m  # noqa: F401  (fixtures)

PROOF = "import pytest\n\n\ndef test_it():\n    pytest.skip('later')\n    assert 1\n"


@pytest.fixture
def copied(m):
    """Qwen edited a.txt as asked, and ran the check, which copied the proof in."""
    d = m.root / ".mates" / "proofs" / "set"
    d.mkdir(parents=True)
    (d / "test_new.py").write_text(PROOF)
    m.send()
    (m.wt / "a.txt").write_text("b\n")
    (m.wt / "tests").mkdir()
    m.copy = m.wt / "tests" / "test_new.py"
    m.copy.write_text(PROOF)
    return m


def _flags(m):
    code, _, err = m.run("diff", 1)
    assert code == 0, err
    return m.task()["flags"]


def test_a_copy_of_the_leads_proof_raises_no_flag(copied):
    assert _flags(copied) == []
    assert "tests/test_new.py" in copied.run("diff", 1)[1]  # it still shows


def test_a_copy_with_one_byte_changed_is_qwens(copied):
    copied.copy.write_text(PROOF.replace("assert 1", "assert 2"))
    assert _flags(copied) == ["test-file:tests/test_new.py", "test-skipped:tests/test_new.py",
                              "unnamed-file:tests/test_new.py"]


def test_the_same_bytes_under_another_name_are_qwens(copied):
    copied.copy.rename(copied.copy.with_name("test_old.py"))
    assert "test-file:tests/test_old.py" in _flags(copied)


def test_an_executable_copy_or_a_link_is_flagged(copied):
    copied.copy.chmod(0o755)
    assert {"exec-bit:tests/test_new.py", "test-file:tests/test_new.py"} <= set(_flags(copied))
    copied.copy.unlink()
    os.symlink("../a.txt", copied.copy)
    assert {"symlink:tests/test_new.py", "test-file:tests/test_new.py"} <= set(_flags(copied))


def test_a_proof_that_runs_as_the_owner_keeps_its_flags(copied):
    (copied.root / ".mates" / "proofs" / "conftest.py").write_text("x = 1\n")
    (copied.wt / "conftest.py").write_text("x = 1\n")
    assert _flags(copied) == ["owner-side:conftest.py", "unnamed-file:conftest.py"]
