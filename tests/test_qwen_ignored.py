"""bin/qwen-ignored: the git-ignored paths a hand launch with the web covers."""
import os
import subprocess
import sys

import pytest

TOOL = os.path.join(os.path.dirname(__file__), "..", "bin", "qwen-ignored")
GIT = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "init.defaultBranch=main"]


def listed(path, keep=None):
    env = {**os.environ, "QWEN_KEEP_FILE": str(keep or "/nonexistent")}
    r = subprocess.run([sys.executable, "-I", TOOL, str(path)], capture_output=True, env=env)
    return r.returncode, sorted(p.decode() for p in r.stdout.split(b"\0") if p), r.stderr.decode()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    subprocess.run([*GIT, "init", "-q", str(r)], check=True)
    (r / ".gitignore").write_text("secret.db\napi/\n.venv/\n.venv-server/\nenvs/\nnode_modules/\nlink\n"
                                  ".claude/settings.local.json\n")
    for d in (".venv-server", "envs/py"):
        (r / d).mkdir(parents=True)
    (r / "envs" / "py" / "pyvenv.cfg").write_text("home = /usr/bin\n")
    (r / ".claude").mkdir()
    (r / ".claude" / "settings.local.json").write_text("{}")
    (r / "secret.db").write_text("s")
    (r / "api").mkdir()
    (r / "api" / "token.json").write_text("t")
    (r / ".venv").mkdir()
    (r / ".venv" / "x").write_text("v")
    (r / "node_modules").mkdir()
    (r / "node_modules" / "y").write_text("n")
    (r / "tracked.txt").write_text("k")
    os.symlink("/etc/hostname", r / "link")
    subprocess.run([*GIT, "-C", str(r), "add", ".gitignore", "tracked.txt"], check=True)
    subprocess.run([*GIT, "-C", str(r), "commit", "-qm", "i"], check=True)
    return r


def test_lists_ignored_files_and_folders_but_not_tool_folders(repo):
    code, paths, _ = listed(repo)
    root = os.path.realpath(repo)
    assert code == 0
    # .venv, .venv-server, a virtualenv by any name, node_modules, the link and tracked files stay;
    # .claude (hooks and settings run as the owner) is listed to go read-only
    assert paths == [f"{root}/api/", f"{root}/secret.db", f"ro:{root}/.claude"]


def test_repo_config_cannot_run_a_program(repo, tmp_path):
    marker = tmp_path / "ran"
    subprocess.run([*GIT, "-C", str(repo), "config", "core.fsmonitor", f"touch {marker}"], check=True)
    assert listed(repo)[0] == 0
    assert not marker.exists()


def test_not_a_repo_fails_so_qwen_refuses_the_web(tmp_path):
    (tmp_path / "plain").mkdir()
    code, paths, err = listed(tmp_path / "plain")
    assert code == 1 and paths == [] and "qwen-ignored:" in err


def test_a_folder_in_the_keep_file_stays_visible(repo, tmp_path):
    (repo / "api" / "token.json").rename(repo / "api" / "notes.txt")  # nothing secret-looking left in it
    keep = tmp_path / "keep"
    keep.write_text(f"# folders Qwen may use\n{os.path.realpath(repo)}/api\n")
    root = os.path.realpath(repo)
    assert listed(repo, keep)[1] == [f"{root}/secret.db", f"ro:{root}/.claude"]


def test_a_kept_folder_with_secret_looking_files_stays_hidden(repo, tmp_path):
    """A web page a hand-launched Qwen read can word its request to the lead; a folder holding keys or
    databases stays hidden even when the keep file lists it."""
    root = os.path.realpath(repo)
    (repo / "api" / "app.sqlite").write_text("x")
    keep = tmp_path / "keep"
    keep.write_text(f"{root}/api\n{root}/secret.db\n")
    code, paths, err = listed(repo, keep)
    assert code == 0 and f"{root}/api/" in paths and f"{root}/secret.db" in paths and "stays hidden" in err
