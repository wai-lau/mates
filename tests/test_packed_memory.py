"""Windows' room for a load while a big game is open: Windows then packs what Linux uses (Memory
Compression), and a load takes it back out of Windows' free memory (loadguard.windows_short)."""
import pytest

import loadguard
from test_loadguard import _ps, _quiet, _smi

GAME = (7086, 10339)  # free and held for Linux, in MB, with a big game open (2027-01-01)


def _linux(monkeypatch, tmp_path, free_mb, total_mb=36084):
    f = tmp_path / "meminfo"
    f.write_text(f"MemTotal: {total_mb * 1024} kB\nMemFree: {free_mb * 1024} kB\n"
                 f"MemAvailable: {27000 * 1024} kB\n")
    monkeypatch.setattr(loadguard, "MEMINFO", f)


def _windows(free_mb, held=None):
    """PowerShell's answer: free KB, then the bytes Windows holds for Linux when it can say."""
    smi = _smi([(16303, 14000, 0)])

    def run(argv, **kw):
        if "Win32_OperatingSystem" in " ".join(argv):
            tail = "" if held is None else f"{held}" if isinstance(held, str) else f"{held << 20}"
            return type("R", (), {"stdout": f"{free_mb * 1024} {tail}\r\n"})()
        return smi(argv, **kw)
    return run


def _refusal(tmp_path, run, models=()):
    return loadguard.load_refusal(run=run, http=_ps(list(models)), tcp=str(tmp_path / "none"))


@pytest.fixture
def quiet(tmp_path, monkeypatch):
    _quiet(tmp_path, monkeypatch)
    _linux(monkeypatch, tmp_path, 1605)


def test_a_load_is_refused_while_a_game_has_linuxs_memory_packed(quiet, tmp_path):
    msg = _refusal(tmp_path, _windows(*GAME))
    assert msg and "7086 MB" in msg and "24140 MB" in msg and "\n" not in msg


def test_nothing_packed_goes_by_the_free_memory_alone(quiet, tmp_path):
    assert _refusal(tmp_path, _windows(4200, 34479)) is None
    assert _refusal(tmp_path, _windows(4200, 36900)) is None  # it holds some that Linux freed
    assert "Windows has only 4000 MB" in _refusal(tmp_path, _windows(4000, 36900))


def test_the_load_takes_no_more_than_the_model_needs(quiet, tmp_path):
    enough = loadguard.LOAD_TAKES_MB + loadguard.WINDOWS_LEFT_MIN_MB
    assert _refusal(tmp_path, _windows(enough, 10339)) is None
    assert _refusal(tmp_path, _windows(enough - 1, 10339))


def test_a_little_packed_is_taken_off_as_it_is(quiet, tmp_path):
    used = 36084 - 1605
    assert _refusal(tmp_path, _windows(5000, used - 2952)) is None
    assert _refusal(tmp_path, _windows(5000, used - 2953))


def test_what_linux_has_free_is_not_packed(quiet, tmp_path, monkeypatch):
    """After a start Windows holds little for Linux because Linux uses little."""
    _linux(monkeypatch, tmp_path, 26000)
    assert _refusal(tmp_path, _windows(7086, 10339)) is None


@pytest.mark.parametrize("held", [None, "0", "x"])
def test_windows_that_cannot_say_what_it_holds_blocks_nothing(quiet, tmp_path, held):
    assert _refusal(tmp_path, _windows(7086, held)) is None


def test_no_figure_for_linuxs_free_memory_blocks_nothing(quiet, tmp_path, monkeypatch):
    f = tmp_path / "meminfo"
    f.write_text("MemTotal: 36950016 kB\nMemAvailable: 30000000 kB\n")
    monkeypatch.setattr(loadguard, "MEMINFO", f)
    assert _refusal(tmp_path, _windows(*GAME)) is None


def test_a_loaded_model_is_used_whatever_is_packed(quiet, tmp_path):
    assert _refusal(tmp_path, _windows(*GAME), [{"name": "q"}]) is None


def test_the_unload_goes_on_reading_free_memory(quiet):
    assert loadguard.windows_free_mb(_windows(3000, 10339)) == 3000
