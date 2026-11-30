"""A public repo's runtime recipe can live outside the repo (Wai's rule keeps .mates/ out of public
repos): LOCAL_DIR/<main checkout key>.sh, lockfiles still read from the commit."""
import os

import pytest

import runtime
from test_runtime import git, head, mkrepo


@pytest.fixture
def local(private_dir, monkeypatch):
    d = private_dir / "config-runtime"
    d.mkdir(mode=0o700)
    monkeypatch.setattr(runtime, "LOCAL_DIR", d)
    return d


def test_a_local_recipe_is_used_when_none_is_committed(tmp_path, local):
    r = mkrepo(tmp_path)
    p = runtime.local_script(r)
    assert p.parent == local and p.name.endswith("-repo.sh")
    p.write_text("# lockfiles: uv.lock\ntrue\n")
    h1 = runtime.runtime_hash(r, head(r))
    assert h1 is not None and runtime.runtime_files(r, head(r)) == [str(p), "uv.lock"]
    (r / "uv.lock").write_text("v2"); git(r, "commit", "-qam", "c2")
    assert runtime.runtime_hash(r, head(r)) != h1  # the lockfile still comes from the commit


def test_the_committed_recipe_wins(tmp_path, local):
    r = mkrepo(tmp_path, "true\n")
    runtime.local_script(r).write_text("echo local\n")
    assert runtime.runtime_files(r, head(r))[0] == runtime.SCRIPT


def test_a_local_recipe_others_could_write_is_refused(tmp_path, local, monkeypatch):
    r = mkrepo(tmp_path)
    p = runtime.local_script(r)
    p.write_text("true\n")
    os.chmod(p, 0o666)  # noqa: S103 - world-writable on purpose: refused
    with pytest.raises(RuntimeError, match="another account"):
        runtime.runtime_hash(r, head(r))
    os.chmod(p, 0o664)  # group-writable: fine while the group is only ours, refused if it is shared
    assert runtime.runtime_hash(r, head(r)) is not None
    monkeypatch.setattr(runtime, "_private_group", lambda gid: False)
    with pytest.raises(RuntimeError, match="another account"):
        runtime.runtime_hash(r, head(r))


def test_a_worktree_finds_its_main_checkout_s_recipe(tmp_path, local):
    r = mkrepo(tmp_path)
    git(r, "worktree", "add", "-q", str(tmp_path / "wt"))
    assert runtime.local_script(tmp_path / "wt") == runtime.local_script(r)
