"""`mates send --include` and `mates merge --copy-back`: untracked working files go in as the task's
base, and Qwen's changes to them come back uncommitted (owner decision, 2026-12-13)."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)
import importlib.machinery
import importlib.util
import os
import re
from pathlib import Path

import pytest

import secretnames

from cli_harness import _env  # noqa: F401  (autouse: the isolated environment every test runs in)
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)

NOTES = "one\ntwo\nthree\n"


def _working_files(m):
    (m.root / "notes.md").write_text(NOTES)
    (m.root / "dir").mkdir()
    (m.root / "dir" / "x.md").write_text("x\n")


def _send_inc(m, spec, text="edit notes.md"):
    return m.run("send", 1, "--reason", "r", "--files", "notes.md", "--include", spec, text)


def _review(m):
    code, out, err = m.run("check", 1, "--", "true")
    assert code == 0, err
    code, out, err = m.run("diff", 1)
    assert code == 0, err
    return out


def test_include_copies_files_and_records_them(m):
    _working_files(m)
    code, _, err = _send_inc(m, "notes.md,dir/")
    assert code == 0, err
    assert (m.wt / "notes.md").read_text() == NOTES and (m.wt / "dir" / "x.md").read_text() == "x\n"
    t = m.task()
    assert t["includes"] == ["notes.md", "dir"] and t["include_base"]
    assert t["base"] == m.git("rev-parse", "HEAD")  # the lead's HEAD stays the task base
    assert m.git("status", "--porcelain") == "?? dir/\n?? notes.md".strip()  # nothing committed


def test_include_refuses_paths_outside_the_repo(m):
    _working_files(m)
    (m.root.parent / "outside.md").write_text("o\n")
    for spec in ("../outside.md", str(m.root.parent / "outside.md"), "missing.md",
                 "dir/../../outside.md", ".git/config"):
        code, _, err = _send_inc(m, spec)
        assert code != 0 and "--include refused" in err, spec
    assert m.buffers() == [] and m.task() is None


def test_include_refuses_symlinks(m):
    _working_files(m)
    os.symlink("notes.md", m.root / "link.md")
    code, _, err = _send_inc(m, "link.md")
    assert code != 0 and "symlink" in err
    os.symlink(m.root.parent, m.root / "dir" / "up")  # a link inside a named folder
    code, _, err = _send_inc(m, "dir")
    assert code != 0 and "symlink" in err and "dir/up" in err
    assert m.buffers() == [] and m.task() is None


def test_include_refuses_secret_names(m):
    _working_files(m)
    (m.root / ".env").write_text("KEY=1\n")
    (m.root / "dir" / "credentials.json").write_text("{}\n")
    for spec, name in ((".env", ".env"), ("dir", "credentials.json"), ("notes.md,.env", ".env")):
        code, _, err = _send_inc(m, spec)
        assert code != 0 and "looks like a secret" in err and name in err, spec
    assert not (m.wt / "notes.md").exists() and m.task() is None


def test_secret_names_match_qwen_ignored():
    loader = importlib.machinery.SourceFileLoader(
        "qwen_ignored", str(Path(__file__).resolve().parent.parent / "bin" / "qwen-ignored"))
    spec = importlib.util.spec_from_loader("qwen_ignored", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    def bare(p):
        return re.sub(r"\s", "", p.pattern)
    assert bare(mod.SECRET_NAME) == bare(secretnames.SECRET_NAME)
    assert mod.SECRET_NAME.flags == secretnames.SECRET_NAME.flags
    assert secretnames.secret_part("a/.env.local/b") == ".env.local"
    assert secretnames.secret_part("docs/notes.md") is None


@pytest.mark.parametrize("name", [
    "token.txt", "tokens.json", "my_token", "GITHUB_TOKEN", "authToken.txt", "api-token",
    "secrets.json", "client_secret.txt", "credentials.json", ".git-credentials", "passwords.txt",
    "passwd", "api_key.txt", "apiKey.json", "private-key.txt", "access_keys.csv", ".env.local",
    "id_rsa", "notes.db", "server.pem"])
def test_secret_names_refused(name):
    assert secretnames.secret_part(name) == name


@pytest.mark.parametrize("name", [
    "tokenizer.py", "detokenize.md", "keyboard.md", "monkey.py", "secretary.md",
    "credentialing.md", "passage.md", "turkey_api.py"])
def test_names_with_a_secret_word_inside_pass(name):
    """Whole words only (owner decision, 2026-12-13): a word that merely contains one is fine."""
    assert secretnames.secret_part(name) is None


def test_diff_and_flags_after_include_show_only_qwen_s_edit(m):
    _working_files(m)
    (m.root / ".gitignore").write_text("ignored.md\n")
    m.git("add", ".gitignore")
    m.git("commit", "-q", "-m", "ignore")
    (m.root / "ignored.md").write_text("i\n")
    assert _send_inc(m, "notes.md,dir,ignored.md")[0] == 0
    (m.wt / "notes.md").write_text("one\nTWO\nthree\n")
    (m.wt / "ignored.md").write_text("i changed\n")
    out = _review(m)
    assert "-two\n+TWO\n" in out and "+one" not in out and "+three" not in out
    assert "+i changed" in out
    assert "dir/x.md" not in out  # included, untouched: not in the diff or the flags
    flags = m.task()["flags"]
    assert not any("dir/x.md" in f for f in flags) and "unnamed-file:ignored.md" in flags
    assert not any("notes.md" in f for f in flags)  # named in --files, edited only


def test_a_resend_carries_the_includes_again(m):
    _working_files(m)
    assert _send_inc(m, "notes.md")[0] == 0
    code, _, err = m.run("send", 1, "--reason", "r", "--files", "notes.md", "again")
    assert code == 0, err  # the included file is the base, not unmerged work
    assert (m.wt / "notes.md").read_text() == NOTES and m.task()["includes"] == ["notes.md"]


def test_plain_merge_refuses_an_include_task(m):
    _working_files(m)
    assert _send_inc(m, "notes.md")[0] == 0
    (m.wt / "notes.md").write_text("edited\n")
    _review(m)
    head = m.git("rev-parse", "HEAD")
    code, _, err = m.run("merge", 1, "-m", "x")
    assert code != 0 and "--copy-back" in err and m.git("rev-parse", "HEAD") == head


def test_copy_back_writes_changes_uncommitted(m):
    _working_files(m)
    head = m.git("rev-parse", "HEAD")
    assert _send_inc(m, "notes.md,dir")[0] == 0
    (m.wt / "notes.md").write_text("one\nTWO\nthree\n")
    (m.wt / "new.md").write_text("new\n")
    (m.wt / "a.txt").write_text("tracked edit\n")
    (m.wt / "dir" / "x.md").unlink()
    _review(m)
    code, out, err = m.run("merge", 1, "--copy-back", "-m", "notes edited", "--ack", "")
    assert code == 0, err
    assert (m.root / "notes.md").read_text() == "one\nTWO\nthree\n"
    assert (m.root / "new.md").read_text() == "new\n"
    assert (m.root / "a.txt").read_text() == "tracked edit\n"
    assert not (m.root / "dir" / "x.md").exists()
    assert m.git("rev-parse", "HEAD") == head  # no commit on the lead's branch
    assert m.git("diff", "--cached", "--name-only") == ""  # nothing staged either
    assert "not committed" in out and m.task() is None
    assert m.log()[-1]["outcome"] == "accepted"
    assert m.git("rev-parse", "HEAD", cwd=m.wt) == head and not (m.wt / "new.md").exists()


def test_copy_back_refuses_a_local_edit(m):
    _working_files(m)
    assert _send_inc(m, "notes.md")[0] == 0
    (m.wt / "notes.md").write_text("qwen's\n")
    (m.wt / "new.md").write_text("new\n")
    _review(m)
    (m.root / "notes.md").write_text("the lead's own edit\n")
    code, _, err = m.run("merge", 1, "--copy-back")
    assert code != 0 and "notes.md has local changes" in err
    assert (m.root / "notes.md").read_text() == "the lead's own edit\n"
    assert not (m.root / "new.md").exists() and m.task() is not None  # nothing copied, still open


def test_copy_back_refuses_deleting_a_locally_changed_file(m):
    _working_files(m)
    assert _send_inc(m, "dir")[0] == 0
    (m.wt / "dir" / "x.md").unlink()
    _review(m)
    (m.root / "dir" / "x.md").write_text("changed by the lead\n")
    code, _, err = m.run("merge", 1, "--copy-back")
    assert code != 0 and "dir/x.md has local changes" in err
    assert (m.root / "dir" / "x.md").read_text() == "changed by the lead\n"


def test_a_log_row_after_include_flags_no_included_file(m):
    _working_files(m)
    assert _send_inc(m, "notes.md,dir")[0] == 0
    code, _, err = m.run("discard", 1, "--withdrawn", "--cause", "a change of plan")
    assert code == 0, err
    assert m.log()[-1]["flags"] == []


def test_include_never_writes_through_a_link_qwen_left(m):
    (m.root / ".gitignore").write_text("dir\n")  # a link is no folder to git: no slash
    m.git("add", ".gitignore")
    m.git("commit", "-q", "-m", "ignore")
    _working_files(m)
    outside = m.t / "outside"
    outside.mkdir()
    m.git("reset", "-q", "--hard", cwd=m.wt)
    m.git("merge", "-q", "--ff-only", "main", cwd=m.wt)
    os.symlink(outside, m.wt / "dir")  # ignored, so the reset's clean leaves it
    code, _, err = _send_inc(m, "dir")
    assert code == 0, err
    assert list(outside.iterdir()) == [] and (m.wt / "dir" / "x.md").read_text() == "x\n"
    assert not (m.wt / "dir").is_symlink()
