import contextlib
import hashlib
import http.client
import json
import os
import sqlite3
import stat
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

import cli
import logrec
from gitsafe import git_lead, git_safe

def _message(text, worktree):
    return f"[from Claude] {text}\n{cli.ASK_SUFFIX.format(worktree=worktree)}"


# Qwen's .mates folder is Qwen's: every read, delete or write there goes through a
# folder fd opened without following links, so a planted link cannot point Wai's
# process at other files (done.md -> ~/.ssh/id_ed25519 would print it to the lead).

def _mates_fd(wt, create=False):
    p = Path(wt) / ".mates"
    if create:
        with contextlib.suppress(FileExistsError):
            os.mkdir(p, 0o755)
    try:
        return os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise cli.Unsafe(f"{p} is not a plain folder ({e.strerror})") from e


def read_protocol(wt, name):
    """The text of `.mates/<name>` (cut at TEXT_MAX), or None if there is none."""
    hit = read_protocol_file(wt, name)
    return None if hit is None else hit[0]


def read_protocol_file(wt, name):
    """(text, mtime) of `.mates/<name>` (text cut at TEXT_MAX), or None if there is none."""
    d = _mates_fd(wt)
    if d is None:
        return None
    try:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=d)
        except FileNotFoundError:
            return None
        except OSError as e:
            raise cli.Unsafe(f".mates/{name} cannot be read safely ({e.strerror})") from e
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise cli.Unsafe(f".mates/{name} is not a plain file")
            data = os.read(fd, cli.TEXT_MAX * 4)
        finally:
            os.close(fd)
    finally:
        os.close(d)
    return data.decode("utf-8", "replace").strip()[:cli.TEXT_MAX], st.st_mtime


def clear_protocol(wt):
    d = _mates_fd(wt)
    if d is None:
        return
    try:
        for name in cli.PROTOCOL:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name, dir_fd=d)  # a link itself is removed, never its target
    finally:
        os.close(d)


def _unsafe(fn, *args):
    try:
        return fn(*args)
    except cli.Unsafe as e:
        cli.die(f"refusing: {e}")


def _lead_head(root):
    return git_lead(root, "rev-parse", "HEAD").stdout.strip()


def _keep(root, n, commit):
    """Point a new `refs/mates/discarded/<n>-<ts>` at `commit`; returns the ref."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for i in range(100):
        ref = f"refs/mates/discarded/{n}-{stamp}" + (f"-{i}" if i else "")
        if git_lead(root, "update-ref", ref, commit, "", check=False).returncode == 0:  # create only
            return ref
    raise cli.GitError(f"cannot create a refs/mates/discarded/{n}-{stamp} ref")


def _snapshot_commit(root, n, base, tree, why):
    return git_lead(root, "commit-tree", tree, "-p", base, "-m", f"mates qwen-{n}: {why}").stdout.strip()


def _reset_worktree(root, n, branch, commit):
    """Put Qwen worktree n on `branch` at `commit`: tracked files as in `commit`, the
    worktree's own index matching, and untracked files outside `.mates/` removed
    (ignored ones stay). Callers keep a snapshot first if anything there matters."""
    _, admin, _ = cli.gitsafe.dirs(root, n)
    idx = admin / "index"
    # each in a sandbox where only the worktree and its git files are writable (gitsafe._sandbox)
    git_safe(root, n, "read-tree", "HEAD", index=idx, attrs=commit, branch=branch)  # so reset deletes only files HEAD tracks
    git_safe(root, n, "symbolic-ref", "HEAD", f"refs/heads/{branch}", index=idx, attrs=commit, branch=branch)
    git_safe(root, n, "reset", "-q", "--hard", commit, index=idx, attrs=commit, branch=branch)
    git_safe(root, n, "clean", "-fdq", "--", ".", ":!.mates", index=idx, attrs=commit, branch=branch)


def _task(base, direct=False, summary=None, reason=None, files=()):
    now = time.time()
    return {"id": uuid.uuid4().hex[:12], "summary": summary, "reason": reason, "files": list(files),
            "base": base, "direct": direct, "sent_ts": None if direct else now, "attempt_ts": now,
            "paste_ts": None if direct else now, "attempts": 0 if direct else 1, "opencode_session": None,
            "questions": [], "updates": [], "diffed_tree": None, "flags": [], "checked_tree": None, "check_cmd": None}


def _clear_review(task):
    task.update(checked_tree=None, check_cmd=None, diffed_tree=None, flags=[])


def answered_by():
    """[<model>] that the Ollama server `qwen host` names has loaded now ([] if none),
    or None when there is no server."""
    try:
        r = subprocess.run([cli.session._qwen(), "host"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    host = r.stdout.strip()
    if r.returncode != 0 or not host:
        return None
    try:
        with urllib.request.urlopen(f"http://{host}/api/ps", timeout=5) as resp:
            models = json.load(resp).get("models") or []
        name = models[0].get("name") or models[0].get("model") if models else None
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return None
    return [name] if name else []


def _costs(root, entry, t):
    """The cost fields of the attempt on entry's task `t` that just finished."""
    now = time.time()
    tokens = compactions = last = stalled = None
    try:  # every session in the worktree: a pane restart or a lost session id still counts
        db = cli.session.opencode_db(root)
        tokens, compactions, last = cli.session.opencode_usage(entry["worktree"], db, t["attempt_ts"])
        stalled = cli.session.opencode_stalls(entry["worktree"], db, t["attempt_ts"])  # hung streams, timeouts
    except (OSError, subprocess.CalledProcessError, sqlite3.Error) as e:
        print(f"mates: cannot read Qwen's tokens: {e}", file=sys.stderr)
    # finish: Qwen's last reply in this attempt; with none (Wai's own work), now
    rec = {"worker_wall_s": round(max(0.0, (last or now) - t["attempt_ts"]), 1), "worker_stalled_s": stalled,
           "worker_tokens": tokens,
           "compactions": compactions, "answered_by": answered_by()}
    state = cli.session.load(root) or {}
    # the lead's work on this attempt: since the send (lead_since is set there), split by kind
    rec.update(cli.session.lead_cost_fields(cli.session.transcript_path(root, state), entry["n"],
                                            entry.get("lead_since") or 0))
    entry["lead_since"] = now  # the next attempt's lead tokens start here (the caller saves)
    return rec


def log_attempt(root, entry, outcome, qwen_share=None, tree=None, full_diff_read=None, cause=None):
    """Append the log line for the attempt on entry's task that just finished. `qwen_share`:
    the share (0-100) of the task Qwen completed, weighed by difficulty, when the task ends.
    `tree` and `full_diff_read` override the task's checked/diffed trees (used by discard --fixed).
    `cause`: a short reason for the close."""
    t = entry["task"]
    checked = t.get("checked_tree")
    # a review clears check_cmd (sendback, sync): the row then names the check the task was sent with
    # (the retro for 11-18: sent-back and escalated rows logged check: null while send_check was set)
    check = t.get("check_cmd") or t.get("send_check")
    rec = {"repo": str(root), "task_id": t["id"], "summary": t.get("summary") or "", "route": "qwen",
           "reason": t.get("reason"), "attempts": t.get("attempts", 0), "outcome": outcome, "pane": entry["n"],
           "check": check, "send_check": t.get("send_check"),
           "check_sha": hashlib.sha256(check.encode()).hexdigest() if check else None,
           "tree": tree if tree is not None else checked, "flags": t.get("flags") or [],
            "full_diff_read": full_diff_read if full_diff_read is not None
                              else (checked is not None and t.get("diffed_tree") == checked),
            "red_on_base": t.get("red_on_base"), "base": t.get("base"), "lead_moved": cli.gitsafe.lead_moved(root, t.get("base")),
            "questions": t.get("questions") or [], "updates": t.get("updates") or [], **_costs(root, entry, t)}
    if qwen_share is not None:
        rec["qwen_share"] = qwen_share
    if cause is not None:
        rec["cause"] = cause
    if not rec["flags"] and outcome != "accepted" and t.get("base"):
        # An attempt that ends before `mates diff` ran (sent back, escalated, failed) still gets its
        # guard flags, from the worktree as it is (the retro for 11-17: one left 4 scratch files at
        # the repo root and logged flags: []; Wai said yes to this).
        rec["flags"] = own_flags(root, entry["n"], t)
    logrec.write(cli.LOG, rec)


def own_flags(root, n, task):
    """Guard flags for Qwen's own changes in worktree n, for a log row; [] when they cannot be
    read (never fails the log line). The diff runs from the task base, unless the worktree's HEAD
    is now another commit of the lead's branch (a resend or discard resets it to the lead HEAD
    before the row is logged): then from that HEAD, so the lead's commits since the send never
    count as Qwen's (a retro, 2026-12-08: a withdrawn task with no Qwen edits logged the lead's
    files). Sync moves the base with HEAD, so its merged-in lead commits are never counted. A
    HEAD the lead lacks (commits in a hand-launched worktree) keeps the task base. Files sent
    with --include count from their include base, as in `mates diff`, unless a reset has
    cleared the worktree (then they are gone, not deleted by Qwen)."""
    try:
        base = task["base"]
        head = git_safe(root, n, "rev-parse", "HEAD").stdout.strip()
        if head != base and git_lead(root, "merge-base", "--is-ancestor", head, "HEAD",
                                     check=False).returncode == 0:
            base = head
        elif task.get("include_base") and cli.worktree_dirty(root, n):
            base = task["include_base"]
        return cli._snapshot_diff(root, n, {**task, "base": base, "include_base": None})[4]
    except Exception:
        return []


MAX_ATTEMPTS = 2  # lead.md: two failed attempts, then the lead does the task itself


def _remind(n, task):
    if task["attempts"] >= MAX_ATTEMPTS:
        print(f"mates: this is attempt {task['attempts']} on this task, the last; if it fails, "
              f"mates discard {n} --share P and do it yourself", file=sys.stderr)
