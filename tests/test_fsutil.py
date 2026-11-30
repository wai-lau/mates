"""fsutil.private_dir under a loose umask: every folder it makes must be private."""
import os
import stat

from mates import fsutil


def test_private_dir_makes_private_parents_whatever_the_umask(private_dir):
    tmp_path = private_dir
    os.chmod(tmp_path, 0o700)
    old = os.umask(0o002)  # Wai's shell umask: parents came out group-writable and were then refused
    try:
        p = fsutil.private_dir(tmp_path / "state" / "mates" / "checks")
    finally:
        os.umask(old)
    for d in (tmp_path / "state", tmp_path / "state" / "mates", tmp_path / "state" / "mates" / "checks"):
        assert not os.stat(d).st_mode & (stat.S_IWGRP | stat.S_IWOTH), d
    assert p == str(tmp_path / "state" / "mates" / "checks")


def test_state_dir_tightens_a_mates_folder_made_loose_by_other_code(private_dir, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(private_dir))
    (private_dir / "mates").mkdir()
    os.chmod(private_dir / "mates", 0o775)  # noqa: S103 - as a mkdir(parents=True) under umask 002 leaves it
    p = fsutil.state_dir("checks")
    assert not os.stat(private_dir / "mates").st_mode & stat.S_IWGRP and p.endswith("/mates/checks")
