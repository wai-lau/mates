"""Which model a log row says answered: the one OpenCode wrote into its replies, not the one the
server has loaded when the row is written."""

# ruff: noqa: F811  (the m fixture is imported; tests take it as an argument by name)
import time

import cli
import session
import tasklog
from cli_harness import _checked_and_diffed, _env, m  # noqa: F401  (fixtures)


def _reply(m, at, model, sid="ses_1", role="assistant", **extra):
    more = {} if model is None else {"modelID": model}
    m.msg(sid, role, at, completed_s=at + 1, finish="stop", tokens=(1, 1), **more, **extra)


def _models(m, since):
    return session.opencode_models(str(m.wt), m.db, since)


def test_the_models_of_the_replies_since_the_send(m):
    now = time.time()
    m.ses("ses_1")
    _reply(m, now - 50, "older-model")
    for at, model in ((1, "big"), (2, "small"), (3, "big"), (4, None), (5, ""), (6, ["x"])):
        _reply(m, now + at, model)
    _reply(m, now + 7, "of-the-user", role="user")
    assert _models(m, now) == ["big", "small"]
    assert _models(m, now + 100) == []


def test_replies_of_another_worktree_and_of_a_subagent_do_not_count(m):
    now = time.time()
    m.ses("ses_1")
    m.ses("ses_2", directory="/elsewhere")
    m.ses("ses_3")
    con = cli.sqlite3.connect(m.db)
    con.execute("UPDATE session SET parent_id = 'ses_1' WHERE id = 'ses_3'")
    con.commit()
    con.close()
    _reply(m, now + 1, "mine")
    _reply(m, now + 1, "other", sid="ses_2")
    _reply(m, now + 1, "child", sid="ses_3")
    assert _models(m, now) == ["mine"]


def test_no_database_is_no_model(m, tmp_path):
    assert session.opencode_models(str(m.wt), tmp_path / "none.db", 0) == []


def test_the_row_names_it_without_asking_the_server(m, monkeypatch):
    assert not hasattr(tasklog, "answered_by") and not hasattr(cli, "answered_by")
    m.on_enter_creates_session("ses_1")
    m.send()
    _reply(m, m.task()["attempt_ts"] + 1, "qwen-y:latest")
    _checked_and_diffed(m)
    assert m.run("merge", 1)[0] == 0
    assert m.log()[-1]["answered_by"] == ["qwen-y:latest"]


def test_a_database_that_cannot_be_read_gives_null(m):
    m.on_enter_creates_session("ses_1")
    m.send()
    m.db.write_bytes(b"this is not a sqlite file at all" * 200)
    assert m.run("discard", 1, "--share", "0")[0] == 0
    assert m.log()[-1]["answered_by"] is None
