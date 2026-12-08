"""Guard flags on a log row describe only Qwen's own changes: the lead's commits after the send
never count as Qwen's (a retro, 2026-12-08: a withdrawn task with no Qwen edits logged
unnamed-file and authorship flags from the lead's own commits)."""
# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)

from cli_harness import Mates, _env  # noqa: F401  (autouse: the isolated test environment)
from cli_harness import m  # noqa: F401  (a fixture: tests take it as an argument)

LEAD_TEXT = "notes the lead wrote with claude\n"  # an unnamed file that also raises authorship
QWEN_TEXT = "a qwen edit\n"  # a.txt is named in the brief: only authorship:a.txt


def _withdraw(m):
    code, _, err = m.run("discard", 1, "--withdrawn", "--cause", "a change of plan")
    assert code == 0, err
    rec = m.log()[-1]
    assert rec["outcome"] == "withdrawn"
    return rec


def test_lead_commit_after_send_with_no_qwen_edits_logs_no_flags(m):
    m.send()
    m.lead_commit("lead.txt", LEAD_TEXT)
    rec = _withdraw(m)
    assert rec["lead_moved"] is True and rec["flags"] == []


def test_lead_commit_after_send_flags_only_qwen_s_edit(m):
    m.send()
    m.lead_commit("lead.txt", LEAD_TEXT)
    (m.wt / "a.txt").write_text(QWEN_TEXT)
    rec = _withdraw(m)
    assert rec["flags"] == ["authorship:a.txt"]


def test_files_merged_in_by_sync_raise_no_flags(m):
    m.send()
    (m.wt / "a.txt").write_text(QWEN_TEXT)
    m.lead_commit("lead.txt", LEAD_TEXT)
    code, _, err = m.run("sync", 1)
    assert code == 0, err
    m.lead_commit("later.txt", LEAD_TEXT)  # and the lead moves on again after the sync
    rec = _withdraw(m)
    assert rec["flags"] == ["authorship:a.txt"]


def test_a_resend_after_a_lead_commit_logs_no_lead_flags(m):
    m.send()
    m.lead_commit("lead.txt", LEAD_TEXT)
    m.send("fix a.txt again")
    rec = m.log()[-1]
    assert rec["outcome"] == "sent-back" and rec["flags"] == []
