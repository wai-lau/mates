"""A hand-launched Qwen with the web works in a throwaway worktree, entry 0, that the lead
checks, diffs and merges like a pane's (owner rule, 2026-12-01)."""
import subprocess
import sys
from pathlib import Path

import pytest

import hand
import session
from cli_harness import Mates, _env, _lead_window  # noqa: F401  (_env is an autouse fixture)

HAND = Path(__file__).resolve().parent.parent / "mates" / "hand.py"


@pytest.fixture
def m(tmp_path, monkeypatch, capsys, private_dir):
    return Mates(tmp_path, monkeypatch, capsys, private_dir)


def _entry(m):
    return next(q for q in session.load(str(m.root))["qwens"] if q["n"] == 0)


def test_prepare_makes_a_worktree_at_head_and_entry_0(m):
    path, kept = hand.prepare(m.root)
    assert not kept and path == m.root / ".claude" / "worktrees" / "mates-qwen-0"
    head = m.git("rev-parse", "HEAD").strip()
    assert subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip() == head
    e = _entry(m)
    assert e["hand"] and e["closed"] and e["worktree"] == str(path) and e["branch"] == "mates/qwen-0"


def test_prepare_keeps_unmerged_work_and_resets_when_clean(m):
    path, _ = hand.prepare(m.root)
    (path / "a.txt").write_text("qwen\n")
    assert hand.prepare(m.root) == (path, True)
    assert (path / "a.txt").read_text() == "qwen\n"
    subprocess.run(["git", "-C", str(path), "checkout", "-q", "--", "a.txt"], check=True)  # nothing left to merge
    m.lead_commit("b.txt", "lead\n")
    assert hand.prepare(m.root) == (path, False)
    assert (path / "b.txt").read_text() == "lead\n"  # fresh at the lead's new HEAD


def test_prepare_runs_as_a_script_with_isolated_python(m):
    r = subprocess.run([sys.executable, "-I", str(HAND), "prepare", str(m.root)], capture_output=True, text=True,
                       cwd="/")
    assert r.returncode == 0, r.stderr
    path, how = r.stdout.splitlines()
    assert Path(path).is_dir() and how == "fresh"


def test_the_lead_checks_diffs_and_merges_hand_work(m):
    path, _ = hand.prepare(m.root)
    (path / "a.txt").write_text("from the web\n")
    code, out, err = m.run("check", 0, "--", "true")
    assert code == 0, out + err
    code, out, err = m.run("diff", 0)
    assert code == 0, out + err
    code, _, err = m.run("merge", 0, "-m", "hand work")
    assert code == 0, err
    assert (m.root / "a.txt").read_text() == "from the web\n"


def test_send_refuses_the_hand_entry_and_add_skips_it(m):
    hand.prepare(m.root)
    code, _, err = m.run("send", 0, "--reason", "x", "--files", "a.txt", "do it")
    assert code != 0 and "hand-launched" in err
    _lead_window(m, "%2", ["%0 0 100 200 0 50", "%1 101 99 200 0 50"])
    code, _, err = m.run("add")
    assert code == 0, err
    assert _entry(m)["closed"] and _entry(m)["hand"]  # add opened pane 2, never entry 0
    assert {q["n"]: q["closed"] for q in m.state()["qwens"]} == {0: True, 1: False, 2: False}
