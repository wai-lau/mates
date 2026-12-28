"""The hook that reminds a lead to log its work: one line per 100,000 tokens written since the
repo's last log entry, and silence, with exit code 0, whenever anything is wrong."""
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mates"))
import logremind

SID = "11111111-2222-3333-4444-555555555555"
T0 = 1_798_300_000


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))


class Lead:
    """One lead's transcript, log and state in a folder of its own."""

    def __init__(self, tmp):
        self.home, self.root = tmp / "home", "/repo/a"
        self.talk, self.log = tmp / "talk.jsonl", self.home / ".claude" / "mates" / "log.jsonl"
        self.log.parent.mkdir(parents=True)
        self.talk.write_text("")
        self.n = 0

    def write(self, tokens, at, mid=None, **more):
        self.n += 1
        row = {"type": "assistant", "timestamp": _iso(at),
               "message": {"id": mid or f"m{self.n}", "usage": {"output_tokens": tokens}}, **more}
        with open(self.talk, "a") as f:
            f.write(json.dumps(row) + "\n")

    def logged(self, at, repo=None, **more):
        row = {"repo": repo or self.root, "ts": _iso(at)[:19] + "Z", **more}
        with open(self.log, "a") as f:
            f.write(json.dumps(row) + "\n")

    def env(self):
        return {**os.environ, "HOME": str(self.home), "MATES_ROOT": self.root}

    def prompt(self, stdin=None):
        hook = {"session_id": SID, "transcript_path": str(self.talk), "prompt": "hi"}
        r = subprocess.run(["bash", "-c", logremind.COMMAND], env=self.env(), text=True,
                           input=json.dumps(hook) if stdin is None else stdin, capture_output=True)
        assert r.returncode == 0 and r.stderr == ""
        return r.stdout


@pytest.fixture
def lead(tmp_path):
    a = Lead(tmp_path)
    assert a.prompt() == ""  # the first prompt only marks where the counting starts
    return a


def test_one_line_after_each_100k_tokens(lead):
    lead.write(99_000, T0)
    assert lead.prompt() == ""
    lead.write(2_000, T0 + 1)
    said = lead.prompt()
    assert said.count("\n") == 1 and "101k tokens" in said and "mates log-route" in said
    assert lead.prompt() == ""  # said once for this 100,000
    lead.write(98_000, T0 + 2)
    assert lead.prompt() == ""
    lead.write(1_500, T0 + 3)
    assert "200k tokens" in lead.prompt()


def test_a_long_turn_past_several_marks_gets_one_line(lead):
    lead.write(350_000, T0)
    assert lead.prompt().count("\n") == 1
    lead.write(40_000, T0 + 1)
    assert lead.prompt() == ""


def test_a_log_entry_starts_the_count_again(lead):
    lead.write(90_000, T0)
    assert lead.prompt() == ""
    lead.write(50_000, T0 + 10)
    lead.logged(T0 + 20)
    lead.write(60_000, T0 + 30)
    assert lead.prompt() == ""  # 60,000 since the entry
    lead.write(45_000, T0 + 40)
    assert "105k tokens" in lead.prompt()


def test_rows_that_are_not_the_leads_work_do_not_count(lead):
    lead.write(60_000, T0)
    lead.logged(T0 + 5, event="idle-close")
    lead.logged(T0 + 5, event="restart")
    lead.logged(T0 + 5, repo="/repo/b")
    lead.write(60_000, T0 + 10)
    assert "120k tokens" in lead.prompt()


def test_a_reply_on_several_lines_counts_once_also_across_prompts(lead):
    lead.write(60_000, T0, mid="x")
    lead.write(60_000, T0, mid="x")
    assert lead.prompt() == ""
    lead.write(70_000, T0 + 1, mid="x")
    assert lead.prompt() == ""  # 70,000, not 190,000
    lead.write(200_000, T0 + 2, isSidechain=True)
    assert lead.prompt() == ""


def test_a_half_written_line_is_read_at_the_next_prompt(lead):
    lead.write(150_000, T0)
    whole = lead.talk.read_text()
    lead.talk.write_text(whole[:40])
    assert lead.prompt() == ""
    lead.talk.write_text(whole)
    assert "150k tokens" in lead.prompt()


def test_an_old_transcript_is_not_read_from_the_start(tmp_path):
    a = Lead(tmp_path)
    a.write(5_000_000, T0)
    assert a.prompt() == ""
    assert a.prompt() == ""


def test_more_than_the_limit_since_the_last_prompt_is_skipped(lead, monkeypatch):
    state = lead.log.parent / "log-remind" / f"{SID}.json"
    with open(lead.talk, "a") as f:
        f.truncate(logremind.MAX_READ + 10)  # sparse: takes no disk
    assert lead.prompt() == ""
    assert json.loads(state.read_text())["at"] == logremind.MAX_READ + 10


@pytest.mark.parametrize("stdin", ["", "no json", "[]", "{}", '{"session_id": "../../x"}'])
def test_silent_on_bad_input(lead, stdin):
    lead.write(150_000, T0)
    assert lead.prompt(stdin) == ""


def test_silent_when_its_files_are_broken_or_gone(lead):
    state = lead.log.parent / "log-remind" / f"{SID}.json"
    state.write_text("{broken")
    lead.write(150_000, T0)
    assert lead.prompt() == ""
    lead.log.write_text("not json\n[]\n{\"repo\": 3}\n")
    assert lead.prompt() == ""
    lead.talk.unlink()
    assert lead.prompt() == ""


def test_a_missing_script_never_blocks_the_prompt():
    """python3 exits 2 when it cannot open its file, and exit code 2 makes Claude Code drop the
    prompt that was typed."""
    gone = logremind.COMMAND.replace("logremind.py", "logremind-gone.py")
    assert gone != logremind.COMMAND
    r = subprocess.run(["bash", "-c", gone], input="{}", capture_output=True, text=True)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_a_slow_read_ends_in_silence(lead, monkeypatch, capsys):
    monkeypatch.setattr(logremind, "LIMIT_S", 0.1)
    monkeypatch.setattr(logremind, "remind", lambda *_: time.sleep(5) or "late")
    start = time.monotonic()
    assert logremind.main("{}") == 0
    assert time.monotonic() - start < 2 and capsys.readouterr().out == ""


def test_the_command_survives_a_path_with_a_space():
    assert shlex.split(logremind.command("/a b/logremind.py"))[1] == "/a b/logremind.py"


def test_each_reminder_is_kept_for_the_retro(lead):
    lead.write(101_000, T0)
    assert "101k tokens" in lead.prompt() and lead.prompt() == ""
    (row,) = (lead.log.parent / "log-remind" / logremind.TOLD).read_text().splitlines()
    row = json.loads(row)
    assert (row["repo"], row["tokens"]) == (lead.root, 101_000)
    assert abs(row["at"] - time.time()) < 60
