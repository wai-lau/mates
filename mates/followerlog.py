"""Follower rows in the audit log, beyond one start and one close: a token count added to a close
already logged (from the retro for 2026-12-22)."""
import cli
import logrec


def start_row(recs, task_id):
    """The follower start `task_id` in `recs`, or None."""
    return next((r for r in recs if r.get("task_id") == task_id and r.get("outcome") == "started"
                 and r.get("route") == "claude-subagent"), None)


def _closes(recs, start_id):
    return [r for r in recs if r.get("for_task") == start_id and r.get("route") == "claude-subagent"
            and r.get("outcome") != "started"]


def log_tokens(args):
    """mates log-tokens ID N: put a follower's token count in its close row, in place."""
    p = cli._parser("log-tokens", "mates log-tokens ID N")
    p.add_argument("id", help="the follower's start row, or the row that closed it")
    p.add_argument("tokens", type=int, help="the follower's tokens (from its completion notice)")
    a = p.parse_args(args)
    if a.tokens <= 0:
        cli.die("the token count must be above 0")
    root = cli._lead_root()

    def pick(recs):
        mine = [r for r in recs if r.get("repo") == root]
        hits = _closes(mine, a.id) or [r for r in mine if r.get("task_id") == a.id
                                       and r in _closes(mine, r.get("for_task"))]
        if not hits:
            cli.die(f"no follower close for {a.id} in this repo; close it with log-route --for "
                    f"{a.id} --worker-tokens {a.tokens}")
        row = hits[-1]
        if isinstance(row.get("worker_tokens"), int) and row["worker_tokens"] > 0:
            cli.die(f"row {row['task_id']} already has {row['worker_tokens']} worker tokens; "
                    "nothing changed")
        return row

    row = logrec.amend(cli.LOG, pick, {"worker_tokens": a.tokens}, drop=("tokens_why",))
    print(f"row {row['task_id']} now has {a.tokens} worker tokens")
    return 0
