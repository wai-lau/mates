"""The refusals that keep Qwen's work, other accounts and the owner's files apart, each on its own.
Several stand behind another one, so a run that broke them one at a time (2026-12-28) turned no
test red. Each test here fails when its one check is taken out."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import os
from pathlib import Path

import pytest

import cli
import fsutil
import gitsafe
import guard
import include
import runtime
from cli_harness import _checked_and_diffed, _env, _idle_since, _old_chat, _reap, m  # noqa: F401
from test_gitsafe import _git, repo  # noqa: F401
from test_runtime import git, head, mkrepo
from test_runtime_local import local  # noqa: F401

ELSE = os.getuid() + 4321  # another account


# --- the paths `mates send --include` takes, and copy-back writes ---

@pytest.mark.parametrize("rel", ["", ".", "..", "../x", "a/../../x", "/etc/hostname"])
def test_a_path_that_leaves_the_repo_is_not_clean(rel):
    with pytest.raises(include.Refused, match="not a path inside the repo"):
        include.clean(rel)


@pytest.mark.parametrize("rel", [".git/config", "a/.git/x", ".mates/x", ".claude/worktrees/w/a"])
def test_git_and_mates_folders_are_not_clean(rel):
    with pytest.raises(include.Refused, match="never copied"):
        include.clean(rel)
    assert include.clean(".claude/notes.md") == ".claude/notes.md"


def test_a_link_is_refused_wherever_it_stands(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "real/x").write_text("x")
    (tmp_path / "dir").symlink_to("real")
    (tmp_path / "link").symlink_to("real/x")
    for rel in ("dir/x", "link"):
        with pytest.raises(include.Refused, match="is a symlink"):
            include._no_link_on_the_way(tmp_path, rel)
    with pytest.raises(include.Refused, match="a symlink"):  # one put there after that look
        include._read(tmp_path, "link")
    with pytest.raises(include.Refused, match="a symlink in the checkout"):
        include._lead_blob(tmp_path, "link")
    with pytest.raises(include.Refused, match="dir/x"):
        include._lead_blob(tmp_path, "dir/x")


def test_a_missing_name_and_too_many_files_are_refused(tmp_path, monkeypatch):
    with pytest.raises(include.Refused, match="no such file or folder"):
        include.collect(tmp_path, "gone.md")
    with pytest.raises(include.Refused, match="no such file"):
        include._read(tmp_path, "gone.md")
    monkeypatch.setattr(include, "MAX_FILES", 2)
    for name in "abc":
        (tmp_path / name).write_text(name)
    assert list(include.collect(tmp_path, "a,b")) == ["a", "b"]  # the limit itself is allowed
    with pytest.raises(include.Refused, match="more than 2 files"):
        include.collect(tmp_path, "a,b,c")


def test_copy_back_makes_folders_keeps_modes_and_refuses_a_link(repo):
    base = _git(repo, "rev-parse", "HEAD")
    wt = gitsafe.worktree(repo, 1)
    (wt / "out").symlink_to("/etc/hostname")
    _git(wt, "add", "-A")
    with pytest.raises(include.Refused, match="a link or submodule"):
        include.plan_copy_back(repo, base, _git(wt, "write-tree"))
    (wt / "out").unlink()
    (wt / "new").mkdir()
    (wt / "new/run.sh").write_text("#!/bin/sh\n")
    (wt / "new/run.sh").chmod(0o755)
    (wt / "plain.txt").write_text("p\n")
    _git(wt, "add", "-A")
    plan = include.plan_copy_back(repo, base, _git(wt, "write-tree"))
    include.copy_back(repo, plan)
    assert (repo / "new/run.sh").stat().st_mode & 0o111
    assert not (repo / "plain.txt").stat().st_mode & 0o111


# --- folders only we can write ---

def test_a_folder_of_another_account_is_not_private(private_dir, monkeypatch):
    assert fsutil.safe_ancestry(private_dir)
    monkeypatch.setattr(fsutil.os, "getuid", lambda: ELSE)
    if os.stat(private_dir).st_uid:  # root owns it on a cloud box, and root is trusted
        assert not fsutil.safe_ancestry(private_dir)
    with pytest.raises(fsutil.UnsafeDir, match="is not a folder of ours"):
        fsutil.private_dir(private_dir / "x")


def test_a_link_is_no_private_folder(private_dir):
    (private_dir / "real").mkdir(mode=0o755)
    (private_dir / "link").symlink_to("real")
    with pytest.raises(fsutil.UnsafeDir, match="is not a folder of ours"):
        fsutil.private_dir(private_dir / "link")
    assert (private_dir / "real").stat().st_mode & 0o777 == 0o755  # nor changed through it


def test_private_dir_gives_the_umask_back(private_dir):
    old = os.umask(0o027)
    try:
        fsutil.private_dir(private_dir / "x")
        assert os.umask(0o027) == 0o027
    finally:
        os.umask(old)


def test_no_claude_runs_in_a_folder_others_can_write(tmp_path, monkeypatch):
    shared = tmp_path / "run"
    shared.mkdir()
    shared.chmod(0o777)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(shared))
    monkeypatch.setattr(fsutil.os, "getuid", lambda: ELSE)  # so /run/user/<uid> is not there
    with pytest.raises(fsutil.UnsafeDir, match="no private runtime folder"):
        fsutil._private_base()


def test_force_rmtree_opens_locked_folders_and_leaves_what_a_link_names(tmp_path):
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "file").write_text("x")
    keep.chmod(0o500)
    d = tmp_path / "d"
    (d / "a/b").mkdir(parents=True)
    (d / "a/b/file").write_text("x")
    (d / "a/link").symlink_to(keep)
    for p in (d / "a/b", d / "a", d):
        p.chmod(0)
    (tmp_path / "top").symlink_to(keep)
    fsutil.force_rmtree(d)
    fsutil.force_rmtree(tmp_path / "top")
    assert not d.exists()
    assert keep.stat().st_mode & 0o777 == 0o500 and (keep / "file").exists()


# --- git on a Qwen worktree ---

@pytest.mark.parametrize("branch", ["", "/abs", "../up", "a/../../up"])
def test_a_branch_name_never_leads_out_of_the_refs(tmp_path, monkeypatch, branch):
    monkeypatch.setattr(gitsafe, "sandbox_bwrap", lambda: "bwrap")
    common = tmp_path / "common"
    with pytest.raises(gitsafe.GitError, match="bad branch name"):
        gitsafe._sandbox(common, tmp_path / "admin", tmp_path, tmp_path / "index", branch)
    assert not common.exists()


def test_promote_moves_objects_and_nothing_else(repo, tmp_path):
    src = tmp_path / "quarantine"
    for name in ("ab/loose", "pack/p.pack", "info/alternates", "abc/x", "ab/c/x", "HEAD"):
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(name)
    (src / "ab/link").symlink_to("/etc/hostname")
    store = repo / ".git/objects"
    before = {p for p in store.rglob("*") if p.is_file()}
    gitsafe.promote(repo, src)
    new = {str(p.relative_to(store)) for p in store.rglob("*") if p.is_file() and p not in before}
    assert new == {"ab/loose", "pack/p.pack"}


def test_a_failed_promote_leaves_no_half_object(repo, tmp_path, monkeypatch):
    (tmp_path / "q/ab").mkdir(parents=True)
    (tmp_path / "q/ab/loose").write_text("x")

    def full(*a):
        raise OSError("disk full")
    monkeypatch.setattr(gitsafe.shutil, "copyfileobj", full)
    with pytest.raises(OSError, match="disk full"):
        gitsafe.promote(repo, tmp_path / "q")
    assert list((repo / ".git/objects/ab").glob("*")) == []


# --- a runtime's recipe ---

@pytest.mark.parametrize("name", ["/etc/hostname", "../up", "."])
def test_a_lockfile_outside_the_repo_is_refused_before_it_is_read(tmp_path, monkeypatch, name):
    monkeypatch.setattr(runtime, "_show", lambda *a: b"read")
    with pytest.raises(RuntimeError, match="not a path inside the repo"):
        runtime._stage(tmp_path, "HEAD", f"# lockfiles: {name}\n".encode(), tmp_path)


def test_a_local_recipe_that_is_a_link_or_not_ours_is_refused(tmp_path, local, monkeypatch):
    r = mkrepo(tmp_path)
    p = runtime.local_script(r)
    (local / "real").write_text("true\n")
    p.symlink_to(local / "real")
    with pytest.raises(RuntimeError, match="another account"):
        runtime.runtime_hash(r, head(r))
    p.unlink()
    p.write_text("true\n")
    assert runtime.runtime_hash(r, head(r))
    monkeypatch.setattr(runtime, "_only_we_write", lambda p: True)  # the owner alone decides here
    monkeypatch.setattr(runtime.os, "getuid", lambda: ELSE)
    with pytest.raises(RuntimeError, match="another account"):
        runtime.runtime_hash(r, head(r))


def test_an_unfinished_or_foreign_runtime_is_not_used(tmp_path, monkeypatch):
    dest, ok = tmp_path / "rt", tmp_path / "rt.ok"
    dest.mkdir()
    assert not runtime._built(dest, ok)  # no mark: the build stopped half way
    ok.touch()
    assert runtime._built(dest, ok)
    monkeypatch.setattr(runtime.os, "getuid", lambda: ELSE)
    assert not runtime._built(dest, ok)


# --- what the lead is told before a merge, and which files are flagged ---

@pytest.mark.parametrize("full", [False, True])
def test_the_repo_s_own_hooks_folder_is_flagged(m, full):
    git(m.root, "config", "core.hooksPath", str(m.root / "tools/hooks") if full else "tools/hooks")
    m.send()
    (m.wt / "tools/hooks").mkdir(parents=True)
    (m.wt / "tools/hooks/pre-push").write_text("echo hi\n")
    assert m.run("check", 1, "--", "true")[0] == 0
    code, out, err = m.run("diff", 1)
    assert code == 0 and "hook-path:tools/hooks/pre-push" in out, err


@pytest.mark.parametrize("hooks", [".", "", "../shared/hooks"])
def test_a_hooks_path_that_is_no_folder_in_the_repo_adds_none(hooks):
    assert guard._hook_dirs(hooks) == list(guard.HOOK_DIRS)


def test_reading_part_of_a_newer_diff_takes_back_the_older_reading(m, monkeypatch):
    _checked_and_diffed(m)
    assert m.task()["diffed_tree"]
    (m.wt / "a.txt").write_text("".join(f"line {i}\n" for i in range(200)))
    monkeypatch.setattr(cli, "DIFF_PART_CHARS", 600)
    code, _, err = m.run("diff", 1)
    assert code == 0 and "this is not the checked snapshot" in err
    assert m.task()["diffed_tree"] is None and m.run("merge", 1)[0] != 0


# --- the idle close ---

def test_a_task_sent_while_the_idle_close_looks_is_kept(m, monkeypatch):
    _idle_since(m, 7200)
    _old_chat(m, 7200)
    real = cli.input_empty

    def sent_meanwhile(pane):
        st = m.state()
        st["qwens"][0]["task"] = {"id": "t-new", "base": "x"}
        cli.session.save(str(m.root), st)
        return real(pane)
    monkeypatch.setattr(cli, "input_empty", sent_meanwhile)
    _reap(m)
    assert "kill-pane -t %1" not in m.tmux_calls()
    q = m.state()["qwens"][0]
    assert q["task"]["id"] == "t-new" and not q.get("closed")


def test_a_pane_whose_last_message_is_unknown_stays_open(m, monkeypatch):
    _idle_since(m, 7200)
    _old_chat(m, 7200)
    monkeypatch.setattr(cli.reaper, "_newest_message_time", lambda q, db: None)
    _reap(m)
    assert "kill-pane -t %1" not in m.tmux_calls() and Path(m.wt).exists()
