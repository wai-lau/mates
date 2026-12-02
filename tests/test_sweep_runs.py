"""bin/qwen-home.sh sweep_runs: run folders of qwen processes that died without cleaning up go;
a live owner's folder stays."""
import os
import subprocess
import time
from pathlib import Path

HOME_SH = Path(__file__).resolve().parent.parent / "bin" / "qwen-home.sh"


def test_sweep_keeps_live_owners_and_drops_dead_ones(tmp_path):
    for name in ("run.aaaaaa", "run.bbbbbb", "run.cccccc", "run.dddddd"):
        (tmp_path / name).mkdir()
    (tmp_path / "run.aaaaaa.pid").write_text("999999")       # a dead owner
    (tmp_path / "run.bbbbbb.pid").write_text(str(os.getpid()))  # a live owner
    old = time.time() - 10 * 86400
    os.utime(tmp_path / "run.cccccc", (old, old))             # no record, 10 days old
    (tmp_path / "run.eeeeee").symlink_to(tmp_path / "run.bbbbbb")  # a link is never followed
    subprocess.run(["bash", "-c", f'source "{HOME_SH}"; sweep_runs'], env={**os.environ, "STATE": str(tmp_path)},
                   check=True)
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("run.")) == ["run.bbbbbb", "run.bbbbbb.pid", "run.dddddd", "run.eeeeee"]
