"""scripts/line-limit: no code file over 500 lines, except the baseline, which may only shrink."""
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "line-limit"


def run(repo):
    return subprocess.run(["python3", str(SCRIPT)], capture_output=True, text=True,
                          env={**os.environ, "LINE_LIMIT_ROOT": str(repo)})


def repo_with(tmp_path, files, baseline=""):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "line-limit.baseline").write_text(baseline)
    for name, n in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x\n" * n)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    return tmp_path


def test_a_new_long_file_fails(tmp_path):
    r = run(repo_with(tmp_path, {"mates/a.py": 501, "bin/tool": 10, "README.md": 900}))
    assert r.returncode == 1 and "mates/a.py: 501 lines" in r.stderr and "README" not in r.stderr


def test_a_baseline_file_may_shrink_but_not_grow(tmp_path):
    repo = repo_with(tmp_path, {"mates/cli.py": 900}, "1000 mates/cli.py\n")
    assert run(repo).returncode == 0
    (repo / "mates" / "cli.py").write_text("x\n" * 1001)
    r = run(repo)
    assert r.returncode == 1 and "grew past its baseline of 1000" in r.stderr


def test_a_baseline_file_under_the_limit_must_leave_the_list(tmp_path):
    r = run(repo_with(tmp_path, {"mates/cli.py": 400}, "1000 mates/cli.py\n"))
    assert r.returncode == 1 and "take it off" in r.stderr


def test_the_repo_itself_is_clean():
    assert run(SCRIPT.parent.parent).returncode == 0


def test_a_copy_with_no_git_is_walked(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "line-limit.baseline").write_text("")
    (tmp_path / "mates").mkdir()
    (tmp_path / "mates" / "a.py").write_text("x\n" * 501)
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "big.py").write_text("x\n" * 900)  # skipped
    r = run(tmp_path)
    assert r.returncode == 1 and "mates/a.py: 501 lines" in r.stderr and ".venv" not in r.stderr
