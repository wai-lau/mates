"""`mates retro` end to end (a stub claude, a temp log and a temp mates checkout), plus the input-box,
merge-message and wait tests that sat under the same heading in test_cli.py."""
# ruff: noqa: F811  (the m and rt fixtures are imported; tests take them as arguments by name)
import json
import subprocess
import uuid
from pathlib import Path

import pytest

import cli

from cli_harness import _env  # noqa: F401  (autouse: the same isolated environment as test_cli)
from cli_harness import _capture, _checked_and_diffed, m  # noqa: F401  (m is a fixture)


# --- retro -----------------------------------------------------------------------------

class Retro:
    """`mates retro` with a stub claude (MATES_CLAUDE), a temp log and a temp mates source checkout."""

    def __init__(self, tmp_path, monkeypatch, capsys):
        import retro
        self.t, self.capsys, self.retro = tmp_path, capsys, retro
        monkeypatch.setattr(cli, "LOG", tmp_path / "mates" / "log.jsonl")
        monkeypatch.setenv("HOME", str(tmp_path / "home"))  # never the owner's ~/.claude/issue.py
        import fsutil
        self.run_dir = tmp_path / "run"  # stands in for the user runtime folder (tmp_path is under /tmp)
        self.run_dir.mkdir(mode=0o700)
        monkeypatch.setattr(fsutil, "_private_base", lambda: str(self.run_dir))
        self.src = tmp_path / "src"
        (self.src / "mates").mkdir(parents=True)
        self.lessons = self.src / "mates" / "lead-lessons.md"
        self.lessons.write_text("## Lessons\n\nNone yet. The daily retro rewrites this section.\n")
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        monkeypatch.setattr(retro, "SRC", self.src)
        import leadwake
        self.woken = []  # the live lead is never typed into from a test
        monkeypatch.setattr(leadwake, "wake", lambda root, text: self.woken.append(text) or True)
        monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
        monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@t")
        monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
        monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@t")
        stub = tmp_path / "claude-stub"
        stub.write_text("#!/usr/bin/env python3\n"
                        "import json, os, pathlib, sys\n"
                        f"t = pathlib.Path({str(tmp_path)!r})\n"
                        "n = len(list(t.glob('call-*.json')))\n"
                        "(t / f'call-{n}.json').write_text(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(),\n"
                        "    'mode': os.stat('.').st_mode & 0o777, 'listing': os.listdir('.'),\n"
                        "    'stdin': sys.stdin.read(),\n"
                        "    'api_key': os.environ.get('ANTHROPIC_API_KEY'),\n"
                        "    'no_cache': os.environ.get('DISABLE_PROMPT_CACHING')}))\n"
                        "print(json.dumps([{'type': 'result', 'result': (t / 'reply.json').read_text()}]))\n")
        stub.chmod(0o755)
        monkeypatch.setenv("MATES_CLAUDE", str(stub))
        self.reply()

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.src), *a], check=True, capture_output=True, text=True).stdout

    def reply(self, findings="All fine.", add=(), retire=(), proposals=(), merge=(), groups=None, fixes=None):
        (self.t / "reply.json").write_text(json.dumps({"findings_md": findings, "add": list(add),
                                                       "merge": list(merge), "retire": list(retire),
                                                       "proposals": list(proposals),
                                                       **({"groups": groups} if groups is not None else {}),
                                                       **({"fixes": list(fixes)} if fixes is not None else {})}))

    def line(self, day, **kw):
        import logrec
        rec = {"repo": "/home/x/src/widget", "task_id": uuid.uuid4().hex[:12], "summary": "fix add()",
               "route": "qwen", "reason": "clear check", "outcome": "accepted", "ts": f"{day}T10:00:00Z"}
        rec.update(kw)
        cli.LOG.parent.mkdir(parents=True, exist_ok=True)
        logrec.append(cli.LOG, rec)

    def run(self, *args):
        try:
            code = cli.main(["retro", *map(str, args)])
        except SystemExit as e:
            code = e.code
        cap = self.capsys.readouterr()
        return code, cap.out, cap.err

    def calls(self):
        return [json.loads((self.t / f"call-{i}.json").read_text())
                for i in range(len(list(self.t.glob("call-*.json"))))]

    def retro_file(self, day):
        return cli.LOG.parent / "retros" / f"{day}.md"

    def kept(self):
        return [l[2:] for l in self.lessons.read_text().splitlines() if l.startswith("- ")]


@pytest.fixture
def rt(tmp_path, monkeypatch, capsys):
    return Retro(tmp_path, monkeypatch, capsys)


def test_retro_skips_empty_day(rt):
    rt.line("2026-11-08")
    code, out, err = rt.run("--date", "2026-11-09")
    assert code == 0, err
    assert rt.calls() == [] and not rt.retro_file("2026-11-09").exists()
    assert "no log lines" in out


def test_retro_runs_claude_with_no_tools(rt, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    rt.line("2026-11-09")
    assert rt.run("--date", "2026-11-09")[0] == 0
    (c,) = rt.calls()
    assert c["argv"] == ["-p", "--tools", "", "--strict-mcp-config", "--setting-sources", "project",
                         "--output-format", "json"]
    assert Path(c["cwd"]).parent == rt.run_dir and c["mode"] == 0o700 and c["listing"] == []
    assert not Path(c["cwd"]).exists() and c["api_key"] is None  # removed after the call
    assert "findings_md" in c["stdin"] and c["no_cache"] == "1"


def test_retro_input_has_no_question_text(rt):
    rt.line("2026-11-09", summary="rename the parser", reason="clear check, one file",
            questions=[{"q": "QWEN-SECRET which file?", "a": "use parse.py"}],
            detail="QWEN-TAIL check output")
    rt.line("2026-11-10", summary="tomorrow's task")
    assert rt.run("--date", "2026-11-09")[0] == 0
    (c,) = rt.calls()
    s = c["stdin"]
    assert "QWEN-SECRET" not in s and "QWEN-TAIL" not in s and "tomorrow's task" not in s
    assert "rename the parser" in s and "clear check, one file" in s and "use parse.py" in s
    (rec,) = [json.loads(l) for l in s.split("## Log lines")[1].splitlines() if l.startswith("{")]
    assert rec["questions"] == [{"a": "use parse.py"}]  # the count stays


def test_retro_input_flags_have_no_paths(rt):
    rt.line("2026-11-09", flags=["unnamed-file:src/evil_name_IGNORE_RULES.py", "test-skipped:tests/t.py", "hook-path:x"])
    assert rt.run("--date", "2026-11-09")[0] == 0
    s = rt.calls()[0]["stdin"]
    assert "evil_name" not in s and "tests/t.py" not in s
    (rec,) = [json.loads(l) for l in s.split("## Log lines")[1].splitlines() if l.startswith("{")]
    assert rec["flags"] == ["unnamed-file", "test-skipped", "hook-path"]


def test_retro_rejects_lesson_with_repo_name(rt):
    rt.line("2026-11-09", flags=["unnamed-file:src/gadget.py"])
    rt.reply(add=["Widget tasks need the check named", "Never touch gadget.py", "Briefs name the check"])
    assert rt.run("--date", "2026-11-09")[0] == 0
    assert rt.kept() == ["Briefs name the check"]
    f = rt.retro_file("2026-11-09").read_text()
    assert "Widget tasks need the check named" in f and "Never touch gadget.py" in f


def test_retro_allows_slash_words(rt):
    rt.line("2026-11-09")
    rt.reply(add=["Report pass/fail with the check tail", "Read and/or diff before merge",
                      "Split work 1 / 2 between panes", "Look at ~/notes first", "Check /etc first", "Edit src/app.py carefully"])
    assert rt.run("--date", "2026-11-09")[0] == 0
    assert rt.kept() == ["Report pass/fail with the check tail", "Read and/or diff before merge",
                         "Split work 1 / 2 between panes"]


def test_retro_has_no_lesson_count_cap(rt):
    """Owner rule, 2026-11-16: allow as many lessons as Claude can handle."""
    rt.line("2026-11-09")
    rt.reply(add=["x" * 301, "y" * 300] + [f"lesson number {i}" for i in range(25)])
    assert rt.run("--date", "2026-11-09")[0] == 0
    assert rt.kept() == ["y" * 300] + [f"lesson number {i}" for i in range(25)]
    assert "x" * 301 in rt.retro_file("2026-11-09").read_text()


def test_retro_caps_the_list_size(rt, monkeypatch):
    monkeypatch.setattr(rt.retro, "LESSONS_CHARS_MAX", 400)
    rt.line("2026-11-09")
    rt.reply(add=["y" * 300] + [f"lesson number {i}" for i in range(10)])
    assert rt.run("--date", "2026-11-09")[0] == 0
    assert rt.kept() == ["y" * 300] + [f"lesson number {i}" for i in range(6)]  # 300 + 6 * 15 = 390
    assert "lesson number 6 (over the 400-character list cap)" in rt.retro_file("2026-11-09").read_text()


def test_retro_writes_findings_and_rejects(rt):
    rt.line("2026-11-09")
    rt.reply(findings="## Misroutes\n\nOne task went to Qwen with no check.", add=["z" * 350])
    code, out, err = rt.run("--date", "2026-11-09")
    assert code == 0, err
    f = rt.retro_file("2026-11-09").read_text()
    assert "One task went to Qwen with no check." in f
    assert "z" * 350 in f and "300" in f


def test_retro_appends_proposals(rt):
    rt.line("2026-11-09")
    lead_before = (cli.HERE / "lead.md").read_text()
    (rt.src / "OPEN-QUESTIONS.md").write_text("# Open questions\n\nUpdated 2026-11-01 10:00\n\n## Open\n\n"
                                              "**1. Old question?**\n\n## Offers\n\nnone\n")
    rt.reply(proposals=["Allow two Qwen tasks at once", "Route renames to Qwen"])
    assert rt.run("--date", "2026-11-09")[0] == 0
    q = (rt.src / "OPEN-QUESTIONS.md").read_text()
    open_part = q.split("## Open", 1)[1].split("## Offers", 1)[0]
    assert "**1. Old question?**" in open_part
    assert "Allow two Qwen tasks at once" in open_part and "Route renames to Qwen" in open_part
    assert open_part.count("**NEW. Should mates") == 2  # this home has no issuer to number them
    assert "## Offers\n\nnone" in q and "Updated 2026-11-01 10:00" not in q
    assert (cli.HERE / "lead.md").read_text() == lead_before  # nothing applied
    assert "Allow two Qwen tasks at once" in rt.retro_file("2026-11-09").read_text()


def test_retro_appends_proposals_new_file(rt):
    rt.line("2026-11-09")
    rt.reply(proposals=["Try the bigger model"])
    assert rt.run("--date", "2026-11-09")[0] == 0
    q = (rt.src / "OPEN-QUESTIONS.md").read_text()
    assert "## Open" in q and "**NEW." in q and "Try the bigger model" in q


def test_retro_appends_and_retires_lessons(rt):
    """owner rule, 2026-11-16: the agent that runs the retro appends the lessons itself, without waiting for approval."""
    rt.lessons.write_text("## Lessons\n\n- old lesson one\n- old lesson two\n- old lesson three\n")
    rt.git("commit", "-qam", "lessons")
    rt.line("2026-11-09")
    rt.reply(add=["merged lesson"], retire=[1, 3])
    assert rt.run("--date", "2026-11-09")[0] == 0
    assert rt.kept() == ["old lesson two", "merged lesson"]
    assert "1. old lesson one\n2. old lesson two\n" in rt.calls()[0]["stdin"]  # numbered for retire
    assert rt.git("log", "-1", "--format=%s").strip() == "mates: lessons from retro 2026-11-09"
    assert not (rt.src / "OPEN-QUESTIONS.md").exists()  # nothing waits for approval
    f = rt.retro_file("2026-11-09").read_text()
    assert "Added 1, merged 0, retired 2" in f and "- old lesson three" in f.split("Retired:", 1)[1]


def test_retro_commits_only_lessons_on_main(rt):
    (rt.src / "OPEN-QUESTIONS.md").write_text("x\n")
    (rt.src / ".gitignore").write_text("OPEN-QUESTIONS.md\n")
    rt.git("add", ".gitignore")
    rt.git("commit", "-qm", "ignore")
    rt.line("2026-11-09")
    rt.reply(add=["Briefs name the check"], proposals=["p"])
    assert rt.run("--date", "2026-11-09")[0] == 0
    assert rt.git("log", "-1", "--format=%s").strip() == "mates: lessons from retro 2026-11-09"
    assert rt.git("show", "--name-only", "--format=", "HEAD").split() == ["mates/lead-lessons.md"]
    assert rt.git("status", "--porcelain") == ""
    # another branch: written, not committed
    rt.git("checkout", "-qb", "side")
    rt.line("2026-11-10")
    rt.reply(add=["Second lesson"])
    assert rt.run("--date", "2026-11-10")[0] == 0
    assert rt.kept() == ["Briefs name the check", "Second lesson"]
    assert rt.git("log", "-1", "--format=%s").strip() == "mates: lessons from retro 2026-11-09"
    assert "not committed" in rt.retro_file("2026-11-10").read_text()
    assert "side" in rt.retro_file("2026-11-10").read_text()


def test_retro_no_commit_when_tree_dirty(rt):
    (rt.src / "mates" / "cli.py").write_text("wip\n")
    rt.line("2026-11-09")
    rt.reply(add=["Briefs name the check"])
    assert rt.run("--date", "2026-11-09")[0] == 0
    assert rt.kept() == ["Briefs name the check"]
    assert rt.git("log", "-1", "--format=%s").strip() == "init"
    f = rt.retro_file("2026-11-09").read_text()
    assert "not committed" in f and "mates/cli.py" in f


def test_retro_catches_up_missed_days(rt, monkeypatch):
    import datetime
    monkeypatch.setattr(rt.retro, "_today", lambda: datetime.date(2026, 11, 10))
    rd = cli.LOG.parent / "retros"
    rd.mkdir(parents=True)
    (rd / "2026-11-05.md").write_text("# Retro 2026-11-05\n\nPRIOR-RETRO-TEXT\n")
    for day in ("2026-11-04", "2026-11-05", "2026-11-06", "2026-11-08", "2026-11-09", "2026-11-10"):
        rt.line(day, summary=f"task on {day}")
    code, out, err = rt.run()
    assert code == 0, err
    calls = rt.calls()
    assert len(calls) == 4  # 04, 06, 08, 09 (oldest first); 05 has a retro, 07 has no lines, 10 is today
    assert ["task on 2026-11-04" in calls[0]["stdin"], "task on 2026-11-06" in calls[1]["stdin"],
            "task on 2026-11-08" in calls[2]["stdin"], "task on 2026-11-09" in calls[3]["stdin"]] == [True] * 4
    assert "PRIOR-RETRO-TEXT" in calls[1]["stdin"]
    assert "Retro 2026-11-06" in calls[2]["stdin"] and "PRIOR-RETRO-TEXT" in calls[2]["stdin"]  # last 7 retros
    for day in ("2026-11-04", "2026-11-06", "2026-11-08", "2026-11-09"):
        assert rt.retro_file(day).exists()
    assert not rt.retro_file("2026-11-07").exists() and not rt.retro_file("2026-11-10").exists()
    assert len(rt.git("log", "--format=%s").splitlines()) == 1  # lessons unchanged: no commits
    assert rt.run()[0] == 0 and len(rt.calls()) == 4  # caught up: nothing to do


def test_retro_manual_later_date_does_not_skip_earlier_days(rt, monkeypatch):
    import datetime
    monkeypatch.setattr(rt.retro, "_today", lambda: datetime.date(2026, 11, 10))
    for day in ("2026-11-05", "2026-11-06", "2026-11-08"):
        rt.line(day, summary=f"task on {day}")
    assert rt.run("--date", "2026-11-08")[0] == 0
    assert len(rt.calls()) == 1 and rt.retro_file("2026-11-08").exists()
    assert rt.run()[0] == 0  # the timer's run still covers the earlier days, oldest first
    calls = rt.calls()[1:]
    assert len(calls) == 2
    assert "task on 2026-11-05" in calls[0]["stdin"] and "task on 2026-11-06" in calls[1]["stdin"]


def test_retro_refuses_today_and_later(rt, monkeypatch):
    import datetime
    monkeypatch.setattr(rt.retro, "_today", lambda: datetime.date(2026, 11, 10))
    rt.line("2026-11-10")
    for day in ("2026-11-10", "2026-11-11"):
        code, out, err = rt.run("--date", day)
        assert code != 0 and "not over" in err
    assert rt.calls() == [] and not rt.retro_file("2026-11-10").exists()


def test_retro_bad_reply_writes_nothing(rt):
    rt.line("2026-11-09")
    (rt.t / "reply.json").write_text("not json at all")
    code, _, err = rt.run("--date", "2026-11-09")
    assert code != 0 and "retro" in err
    assert not rt.retro_file("2026-11-09").exists()


def test_retro_runs_without_lead(rt):
    assert "retro" in cli.OPEN_COMMANDS and "retro" in cli.COMMANDS




def test_input_empty_box_mid_screen(m):
    """A fresh session draws the input box under the logo, mid-pane (Wai's first real run)."""
    box = ['┃  Ask anything… "Fix broken tests"',
           "┃  Build·qwen3.8-27b-turbo-heretic:mtp-iq4xsOllama (local, sandboxed)",
           "   tab agentsctrl+p commands",
           "   ● Tip Configure steps to limit agentic iterations per request"]
    lines = ["  logo"] * 24 + box + [""] * 22
    assert len(lines) == 50 and lines[24].startswith("┃  Ask anything")
    _capture(m, "\n".join(lines) + "\n")
    assert cli.input_empty("%1") is True
    _capture(m, "\n".join(lines).replace('Ask anything… "Fix broken tests"', "half a sentence Wai is typ") + "\n")
    assert cli.input_empty("%1") is False


def test_input_empty_ignores_chat_text(m):
    _capture(m, "assistant: the placeholder says Ask anything... until you type\n┃  some typed text\n")
    assert cli.input_empty("%1") is False
    _capture(m, '┃  Ask anything... "Fix a TODO in the codebase"\n')  # ASCII dots, as some terminals draw
    assert cli.input_empty("%1") is True


def test_send_accepts_fresh_pane_box_mid_screen(m):
    _capture(m, "  logo\n" * 24 + '┃  Ask anything… "Fix broken tests"\n' + "\n" * 25)
    m.send()
    assert m.buffers()[-1].startswith("[from Claude] ")


def test_commit_subject_cut_at_word_boundary():
    brief = ("Add a line to README.md saying exactly one line: `OPEN-QUESTIONS.md is gitignored` "
             "and nothing else. Then stop.")
    subj = cli.commit_subject(1, brief)
    assert len(subj) <= 72 and subj.startswith("mates qwen-1: Add a line") and subj.endswith("…")
    body = subj[len("mates qwen-1: "):-1]
    assert brief.startswith(body) and brief[len(body)] in " :,;"  # ends where a word ends
    assert cli.commit_subject(2, "Fix add(). Then run the tests.") == "mates qwen-2: Fix add()."
    assert cli.commit_subject(1, "short") == "mates qwen-1: short"


def test_merge_message_from_brief_or_m(m):
    long = "Make a.txt say b and then explain in great detail why every single word of it matters so much"
    m.send(long)
    _checked_and_diffed(m)
    assert m.run("merge", 1)[0] == 0
    subj = m.git("log", "-1", "--format=%s")
    assert subj == cli.commit_subject(1, long) and len(subj) <= 72 and subj.endswith("…")
    m.send("next")
    _checked_and_diffed(m, "c\n")
    assert m.run("merge", 1, "-m", "fix(a): a.txt says c\n\nwhy: the check wanted c")[0] == 0
    assert m.git("log", "-1", "--format=%B") == "fix(a): a.txt says c\n\nwhy: the check wanted c"
    assert m.log()[-1]["summary"] == "fix(a): a.txt says c"


def test_wait_done_only_when_idle(m):
    """Qwen writes done.md and keeps replying a while: wait holds until OpenCode stops,
    so the check right after is not refused as busy."""
    m.on_enter_creates_session("ses_1")
    m.send()
    t = m.task()["paste_ts"]
    m.msg("ses_1", "user", t + 0.1)
    m.msg("ses_1", "assistant", t + 0.2, completed_s=t + 0.3, finish="tool-calls")  # still mid-reply
    (m.wt / ".mates").mkdir(exist_ok=True)
    (m.wt / ".mates" / "done.md").write_text("a.txt: fixed\ntest status: passed\n")
    code, out, _ = m.run("wait", 1, "--timeout", "0.3")
    assert (code, out) == (1, "timeout\n")
    m.msg("ses_1", "assistant", t + 0.4, completed_s=t + 0.5, finish="stop")
    code, out, _ = m.run("wait", 1, "--timeout", "5")
    assert code == 0 and out.startswith("done: a.txt: fixed")
    assert m.run("check", 1, "--", "true")[0] == 0


def test_rmtree_never_follows_links_and_handles_mode_000(tmp_path):
    import cli
    target = tmp_path / "outside"
    target.write_text("x")
    target.chmod(0o600)
    stage = tmp_path / "stage"
    ro = stage / "ro"
    ro.mkdir(parents=True)
    (ro / "link").symlink_to(target)
    ro.chmod(0o500)
    locked = stage / "locked"
    (locked / "deep").mkdir(parents=True)
    (locked / "deep" / "f").write_text("y")
    (locked / "deep").chmod(0o000)
    locked.chmod(0o000)
    cli._rmtree(stage)
    assert not stage.exists()
    assert target.read_text() == "x"
    assert (target.stat().st_mode & 0o777) == 0o600


def test_a_claude_failure_shows_its_stdout_error(rt):
    """claude -p with JSON output reports an error on stdout, not stderr: the retro's message must
    carry it (12-11: the retro failed with an empty 'claude exited 1:')."""
    rt.line("2026-11-09")
    stub = rt.t / "claude-stub"
    err_json = '{"type":"result","is_error":true,"result":"BOOM-LIMIT"}'
    stub.write_text(f"#!/bin/sh\necho '{err_json}'\nexit 1\n")
    code, _, err = rt.run("--date", "2026-11-09")
    assert code != 0 and "claude exited 1" in err and "BOOM-LIMIT" in err
