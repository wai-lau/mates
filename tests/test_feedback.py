"""The feedback log: refusals a lead hits (written by die), `mates feedback`, and the retro
reading them."""
import json

import pytest

import cli
import feedback
import retro


@pytest.fixture
def fb(tmp_path, monkeypatch):
    """The feedback log (next to cli.LOG, which the autouse fixture moves) and a lead session."""
    monkeypatch.setenv("MATES_LEAD", "1")
    monkeypatch.delenv("MATES_ROOT", raising=False)  # set in a lead's own shell
    monkeypatch.chdir(tmp_path)
    return tmp_path / "feedback.jsonl"


def _rows(p):
    return [json.loads(l) for l in p.read_text().splitlines()]


def _dying(monkeypatch, name="boom"):
    monkeypatch.setitem(cli.COMMANDS, name, lambda args: cli.die("no way", 2))


def test_a_dying_lead_command_logs_its_name_and_message_only(fb, monkeypatch):
    _dying(monkeypatch)
    with pytest.raises(SystemExit) as e:
        cli.main(["boom", "SECRET-BRIEF", "--files", "x"])
    assert e.value.code == 2
    [row] = _rows(fb)
    assert (row["kind"], row["cmd"], row["text"]) == ("refusal", "boom", "no way")
    assert set(row) == {"ts", "repo", "kind", "cmd", "text"}
    assert "SECRET" not in fb.read_text()


def test_an_open_command_refusal_is_not_logged(fb, monkeypatch):
    monkeypatch.setitem(cli.COMMANDS, "list", lambda args: cli.die("no way", 2))
    with pytest.raises(SystemExit):
        cli.main(["list"])
    assert not fb.exists()


def test_an_unwritable_log_changes_nothing(fb, monkeypatch):
    fb.mkdir()  # the log path is a folder: opening it for append fails
    _dying(monkeypatch)
    with pytest.raises(SystemExit) as e:
        cli.main(["boom"])
    assert e.value.code == 2


def test_feedback_command_writes_a_lead_row(fb, capsys):
    assert cli.main(["feedback", "x", "--fix", "y"]) == 0
    [row] = _rows(fb)
    assert (row["kind"], row["cmd"], row["text"], row["fix"]) == ("lead", "feedback", "x", "y")
    assert row["ts"] and "repo" in row
    said = capsys.readouterr()  # and no refusal: this one ran outside a repo, and worked
    assert len(said.out.strip().splitlines()) == 1 and said.err == ""


def _prompt(day):
    return retro._prompt(day, [], "", [], {})


def test_retro_prompt_has_that_days_rows_only(fb):
    rows = [{"ts": "2026-12-01T10:00:00+00:00", "kind": "lead", "text": "DAY-ONE-ROW"},
            {"ts": "2026-12-02T10:00:00+00:00", "kind": "refusal", "text": "DAY-TWO-ROW"}]
    fb.write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n")
    p = _prompt("2026-12-01")
    assert "## Lead friction (data)" in p and "DAY-ONE-ROW" in p and "DAY-TWO-ROW" not in p


def test_retro_prompt_omits_the_section_without_rows(fb):
    assert "## Lead friction" not in _prompt("2026-12-01")
    fb.write_text(json.dumps({"ts": "2026-12-02T10:00:00+00:00", "text": "x"}) + "\n")
    assert "## Lead friction" not in _prompt("2026-12-01")


def test_retro_prompt_caps_the_rows(fb):
    fb.write_text("".join(json.dumps({"ts": "2026-12-01T00:00:00+00:00", "text": f"R{i}X"}) + "\n"
                          for i in range(feedback.ROWS_MAX + 5)))
    p = _prompt("2026-12-01")
    assert "R0X" not in p and f"R{feedback.ROWS_MAX + 4}X" in p
