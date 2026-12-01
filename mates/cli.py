"""mates: Claude Code (the lead) on the left, sandboxed Qwen panes on the right.

`bin/mates` picks the tmux window and runs `cli.py launch` in the lead's pane:
that starts the Qwen panes, saves the state and prints the lead's `claude` argv
NUL-separated, which `bin/mates` runs as its child. The other subcommands are
the lead's tools and refuse unless MATES_LEAD=1 or the caller is a Claude Code session
(CLAUDECODE=1), except launch, list, log, retro and followers. `mates start` makes a Claude session that was
started as plain `claude` the lead.
"""
import argparse
import contextlib
import copy
import hashlib
import http.client
import json
import os
import re
import shlex
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

if __name__ == "__main__":  # panes.py imports cli: let it get this module, not a second copy
    sys.modules.setdefault("cli", sys.modules[__name__])

import delegate
import fsutil
import gitsafe
import layout
import leadprice
import loadguard
import landing
import logrec
import panes
import reaper
import restarts
import review
import runtime
import session
import usage
from gitsafe import GitError, git_lead, git_safe

IDLE_CLOSE_S = 600  # owner rule, 2026-11-27: close them more aggressively to save resources (was 30 min)
REAP_POLL_S = 300

# {worktree}: the pane's worktree, the same path inside the sandbox. OpenCode's write tool takes an absolute
# path, and Qwen once turned `.mates/question.md` into /mates/question.md, which mates never sees (spire 11-12).
ASK_SUFFIX = ("(If any name, file or expected result above is not stated exactly, write your question "
              "to {worktree}/.mates/question.md and stop before editing. Do not edit tests unless told. " + panes.NO_CREDIT + ")")
HERE = Path(__file__).resolve().parent
LEAD_PROMPT = (HERE / "lead.md", HERE / "lead-lessons.md")
QWEN_LIVE = "@mates-qwen-live"  # set on a Qwen pane while its qwen runs (qwen_cmd)
OPEN_COMMANDS = {"launch", "list", "log", "retro", "followers"}  # the rest run only from a lead (see _is_lead)


def die(msg, code=2):
    print(f"mates: {msg}", file=sys.stderr)
    raise SystemExit(code)


def _log_despite_load(root, reason, command):
    """Log, as a pane event (route "pane"), that the lead overrode the CPU-load guard."""
    logrec.write(LOG, {"repo": str(root), "task_id": uuid.uuid4().hex[:12],
                       "summary": f"despite-load {command}", "event": "despite-load", "route": "pane",
                       "reason": reason, "outcome": "closed"})


def _load_guard(root, despite, command):
    """Refuse to start Qwen generating while the machine is loaded (owner rule, 2026-11-29: avoid Qwen when
    system load is high, as a global mates thing). `--despite-load` goes
    ahead, says so and logs it."""
    reason = loadguard.load_refusal()
    if reason is None:
        return
    if despite:
        print(f"mates: {reason}; going ahead (--despite-load)", file=sys.stderr)
        _log_despite_load(root, reason, command)
        return
    die(f"{reason}: Qwen is skipped while the CPU is busy. Route this task to a Claude follower or do it "
        f"yourself (mates {command} --despite-load overrides)")


def _qwen_work_open(skip=None):
    """True while any open Qwen pane, in any repo, holds a task: `skip` is (root, n) of the pane that
    is ending its own. One Ollama serves every repo's panes, so the others count too."""
    for path in sorted(session.STATE_DIR.glob("*.json")):
        try:
            st = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for q in st.get("qwens", []) if isinstance(st, dict) else []:
            if q.get("closed") or not q.get("task") or (str(st.get("root")), q.get("n")) == skip:
                continue
            return True
    return False


def unload_if_idle(root, n):
    """When Qwen pane n's work ends and no other pane has a task, unload the model from Ollama
    (else it stays loaded for OLLAMA_KEEP_ALIVE, 60 minutes). Best effort; one line says what happened."""
    try:
        if _qwen_work_open(skip=(str(root), n)):
            return
        print(f"mates: {loadguard.unload_model()}")
    except Exception as e:  # never fail the command that ended the work
        print(f"mates: could not unload the Qwen model ({e})", file=sys.stderr)


def _claude():
    return os.environ.get("MATES_CLAUDE") or "claude"


def _entry(root, n):
    return {"n": n, "worktree": str(Path(root) / ".claude" / "worktrees" / f"mates-qwen-{n}"),
            "branch": f"mates/qwen-{n}", "opencode_session": None, "closed": False, "task": None,
            "idle_since": None}


# --- the Qwen pane wrapper ----------------------------------------------------------

SANDBOX_VARS = ("QWEN_RUNTIME", "QWEN_PROOFS", "QWEN_CHECK_DIR", "QWEN_ROOT", "QWEN_GIT_RO", "QWEN_BRIEF")


def brief_dir(root, n):
    """The private folder (made if missing) holding pane n's brief for OpenCode's side panel
    (owner rule, 2026-11-18: show the overall plan and/or the instigating prompt in that Qwen panel).
    bin/qwen mounts it read-only for that pane only, never for a check."""
    return leadprice.stamp(Path(fsutil.state_dir("brief", session.repo_key(str(root)), str(n))), root)


def _write_brief(root, n, text):
    """Pane n's panel shows `text` (the lead's brief, as sent) until the task ends; best
    effort: a folder that can't be made safe leaves the panel without it."""
    try:
        d = brief_dir(root, n)
    except (fsutil.UnsafeDir, OSError):
        return
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".brief-")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, d / "brief.md")


def _clear_brief(root, n):
    with contextlib.suppress(OSError, fsutil.UnsafeDir):
        (brief_dir(root, n) / "brief.md").unlink(missing_ok=True)


def sandbox_env(root, runtime, brief=None):
    """The sandbox variables every Qwen launch (pane or check) may set: the runtime and
    the proofs folder, only when they exist. The caller also clears SANDBOX_VARS first,
    so nothing inherited (a tmux server's environment, Wai's shell) enters the sandbox."""
    env = {}
    if brief:
        env["QWEN_BRIEF"] = str(brief)
    if runtime:
        env["QWEN_RUNTIME"] = str(runtime)
    proofs_dir = Path(root) / ".mates" / "proofs"
    if proofs_dir.is_dir():
        env["QWEN_PROOFS"] = str(proofs_dir)
    return env


def qwen_cmd(worktree, opencode_session=None, runtime_dir=None, root=None):
    """The command a Qwen pane runs. It waits for `release_pane` (so the pane is
    tagged before qwen can fail), then runs qwen in the worktree with read-only git,
    but only if the go signal came AND the pane's `@mates` tag is set; otherwise it
    says why and fails (the pane is marked failed), so no untagged qwen ever runs.
    While qwen runs the pane has `@mates-qwen-live=1` (`send` and `answer` need it:
    `#{pane_current_command}` would only ever show this wrapper's bash).
    Exit 0 closes the pane; any other exit marks it `@mates-failed=1` (the tag
    stays) and leaves a shell with the error. That shell runs as Wai, outside the
    sandbox, so it starts in the lead repo `root` (default: the worktree's repo),
    never among Qwen's files."""
    root = root or Path(worktree).parents[2]
    try:  # the panel's brief: panes only; a folder that can't be made safe just shows none
        brief = brief_dir(root, int(Path(worktree).name.rsplit("-", 1)[1]))
    except (fsutil.UnsafeDir, ValueError, IndexError, OSError):
        brief = None
    sets = {**sandbox_env(root, runtime_dir, brief), "QWEN_ROOT": str(worktree), "QWEN_GIT_RO": "1"}
    env = ["env", *(f"-u {k}" for k in SANDBOX_VARS), *(f"{k}={shlex.quote(v)}" for k, v in sets.items())]
    run = [*env, shlex.quote(session._qwen())]
    if opencode_session:
        run += ["-s", shlex.quote(opencode_session)]
    script = ('if ! timeout 30 tmux wait-for "mates-go-$TMUX_PANE"; then '
              'echo "mates: no go signal within 30s; qwen not started" >&2; rc=1; '
              'elif [ -z "$(tmux display -p -t "$TMUX_PANE" \'#{@mates}\')" ]; then '
              'echo "mates: this pane is not tagged; qwen not started" >&2; rc=1; '
              'else '
              f'cd {shlex.quote(str(worktree))} && tmux set-option -p -t "$TMUX_PANE" {QWEN_LIVE} 1 && '
              f'{" ".join(run)}; rc=$?; fi; '
              f'tmux set-option -p -u -t "$TMUX_PANE" {QWEN_LIVE}; '
              '[ "$rc" = 0 ] && exit 0; '
              'tmux set-option -p -t "$TMUX_PANE" @mates-failed 1; '
              'echo "mates: qwen exited $rc; this pane is marked failed (mates send refuses it), '
              'a shell instead" >&2; '
              f'cd {shlex.quote(str(root))} || cd /; '
              'echo "mates: this shell is OUTSIDE the sandbox, in the lead repo $PWD (not the Qwen worktree)" >&2; '
              'exec "${SHELL:-bash}"')
    return "exec bash -c " + shlex.quote(script)


def release_pane(pane):
    """Let a pane started with `qwen_cmd` run qwen (call after tagging it)."""
    subprocess.run([layout.TMUX, "wait-for", "-S", f"mates-go-{pane}"], capture_output=True)


# --- the plan (no tmux, no git) -------------------------------------------------------

def _lead_prompt():
    files = list(LEAD_PROMPT)
    private = Path.home() / ".claude" / "private.md"
    if os.access(private, os.R_OK):
        files.append(private)
    return b"".join(f.read_bytes() for f in files).decode("utf-8", "replace").rstrip("\n")  # as "$(cat ...)"


def _claude_plan(st, root, restore, warnings):
    sid = None
    if restore:
        sid = session.claude_session(root, st["claude_title"]) or st.get("claude_session")
        if sid and not (session.PROJECTS_DIR / session.repo_key(root) / f"{sid}.jsonl").exists():
            warnings.append(f"mates: the Claude conversation {sid} is gone; starting a new one")
            sid = None
    if sid:
        args = ["--resume", sid]
    else:
        sid = str(uuid.uuid4())
        args = ["--session-id", sid, "-n", st["claude_title"]]
    st["claude_session"] = sid
    return args


def _qwen_entries(st, root, restore, warnings):
    if not restore:  # fresh: pane 1 with a new OpenCode session; the rest stay in the state, closed
        q1 = next((q for q in st["qwens"] if q["n"] == 1), None)
        if q1 is None:
            q1 = _entry(root, 1)
            st["qwens"].append(q1)
        q1.update(closed=False, opencode_session=None)
        for q in st["qwens"]:
            q["task"] = None  # launch has kept each open task's work and logged it (_drop_open_tasks)
            if q["n"] != 1:
                q["closed"] = True
        return [q1]
    entries = [q for q in st["qwens"] if not q.get("closed")]
    if not entries:
        warnings.append("mates: no Qwen pane was open; opening pane 1")
        return _qwen_entries(st, root, False, warnings)
    order = [w["pane"] for w in st.get("widths", []) if w["pane"] != "lead"]
    entries.sort(key=lambda q: (order.index(q["n"]) if q["n"] in order else len(order), q["n"]))
    try:
        db = session.opencode_db(root)
    except (OSError, subprocess.CalledProcessError) as e:
        warnings.append(f"mates: cannot find the OpenCode sessions ({e}); Qwen panes start new ones")
        db = None
    for q in entries:
        found = session.opencode_session(q["worktree"], db) if db else None
        if found is None and q.get("opencode_session"):
            warnings.append(f"mates: Qwen pane {q['n']}'s OpenCode session {q['opencode_session']} is gone; "
                            "starting a new one")
        q["opencode_session"] = found
    return entries


def launch_plan(state, root, fresh, claude_args, runtime_dir=None):
    """What `launch` starts, from the saved state (None on a first run). Pure: no
    tmux, no git. Returns {"claude_argv", "qwens": [{"n", "worktree", "cmd"}],
    "warnings", "state"}; the input state is not changed."""
    root = str(root)
    warnings = []
    restore = state is not None and not fresh
    st = copy.deepcopy(state) if state is not None else session.new_state(root)
    st.setdefault("runtime", None)  # an older saved state may lack the key
    if runtime_dir:
        st["runtime"] = str(runtime_dir)
    elif st.get("runtime"):
        if not Path(st["runtime"]).exists():
            warnings.append(f"mates: saved runtime {st['runtime']} is gone; panes start without it "
                            "(the lead runs mates runtime --reason ... to rebuild)")
            st["runtime"] = None
        else:
            warnings.append(f"mates: keeping saved runtime {st['runtime']} (no built runtime given); "
                            "use .mates/runtime.sh + mates runtime --reason ... to make it stick after restarts")
    session_args = _claude_plan(st, root, restore, warnings)
    qwens = []
    for q in _qwen_entries(st, root, restore, warnings):
        q["runtime"] = st["runtime"]  # what this pane runs on (mates runtime restarts the stale ones)
        qwens.append({"n": q["n"], "worktree": q["worktree"],
                      "cmd": qwen_cmd(q["worktree"], q["opencode_session"], st["runtime"], root)})
    return {"claude_argv": _claude_argv(root, session_args, claude_args), "qwens": qwens,
            "warnings": warnings, "state": st}


def _pane_theme():
    """The lead's pane theme: MATES_PANE_THEME from bin/mates; else, when our parent is a bin/mates
    started before it named one (its /restart relaunch runs this launch), pane-<its pid>, made here
    so the statusline has a file to recolour."""
    theme = os.environ.get("MATES_PANE_THEME", "")
    if re.fullmatch(r"pane-\d+", theme):
        return theme
    ppid = os.getppid()
    try:
        args = Path(f"/proc/{ppid}/cmdline").read_bytes().split(b"\0")[:2]
    except OSError:
        return None
    if not any(a.endswith(b"/bin/mates") for a in args):
        return None
    theme = f"pane-{ppid}"
    f = Path.home() / ".claude" / "themes" / f"{theme}.json"
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        if not f.exists():
            f.write_text(json.dumps({"name": theme, "base": "dark", "overrides": {}}) + "\n")
    except OSError:
        return None
    return theme


def _claude_argv(root, session_args, claude_args):
    # Prompt bar = title colour: bin/mates names a theme of its own (MATES_PANE_THEME, like the
    # claude() wrapper in ~/.zshrc does), which ~/.claude/statusline-command.sh recolours.
    theme = _pane_theme()
    settings = ["--settings", json.dumps({"theme": f"custom:{theme}"})] if theme else []
    # MIMALLOC_PURGE_HOLES=0: Claude Code's Bun 1.4.4 segfaulted in its allocator's idle "purge
    # holes" step after hours (Spire, 2026-11-18, exit 139: mi_page_holes_madvisable from the
    # mimalloc scavenger); Bun's mimalloc 3.6.0 reads this switch, and it turns off only that step
    # (Wai said yes to trying it). bin/mates still resumes a lead that crashes.
    return ["env", "-u", "ANTHROPIC_API_KEY", "MATES_LEAD=1", f"MATES_ROOT={root}", "MIMALLOC_PURGE_HOLES=0",
            _claude(), *settings,
            *session_args, "--append-system-prompt", _lead_prompt(), *claude_args]


# --- shared helpers ---------------------------------------------------------------------

def save_state(root, state):
    """Refresh state["widths"] while the mates window is live, then save."""
    lead = session.find_lead(root)
    if lead is not None:
        panes = {lead: "lead"}
        for q in state.get("qwens", []):
            hit = None if q.get("closed") else session.find_pane(root, q["n"])
            if hit:
                panes[hit[0]] = q["n"]
        with contextlib.suppress(RuntimeError):  # widths are cosmetic: keep the saved ones
            state["widths"] = layout.pane_widths(panes)
    session.save(root, state)


def snapshot(root, n, base):
    """The tree of Qwen worktree n as it is now: a temp index seeded with `base`, then
    every change outside `.mates/` added (untracked files too). Tracked `.mates/*`
    keep their `base` version; Qwen's edits there and untracked `.mates/*` never
    reach the tree. New objects go to a private quarantine store and reach the shared
    one (which Qwen panes can read) only after `_verify_snapshot` passes."""
    with tempfile.TemporaryDirectory(prefix="mates-snap-") as tmp:
        idx = Path(tmp) / "index"
        objs = Path(tmp) / "objects"
        objs.mkdir()
        q = {"index": idx, "attrs": base, "objects": objs}
        git_safe(root, n, "read-tree", base, **q)
        # Not `add -A -- . ':!.mates'`: git exits 1 when an excluded path is also ignored
        # (info/exclude lists .mates/). Add everything, then put .mates back as it was at base.
        git_safe(root, n, "add", "-A", "--", ".", **q)
        git_safe(root, n, "rm", "-r", "-f", "-q", "--cached", "--ignore-unmatch", "--", ".mates", **q)
        kept = git_safe(root, n, "ls-tree", "-r", "-z", "--full-tree", base, "--", ".mates", **q).stdout
        if kept:
            git_safe(root, n, "update-index", "-z", "--index-info", input=kept, **q)
        tree = git_safe(root, n, "write-tree", **q).stdout.strip()
        _verify_snapshot(root, n, base, tree, objs)
        gitsafe.promote(root, objs)
    return tree


def _read_nofollow(top, rel):
    """(mode, bytes) of worktree path `rel` with no link followed on the way: "120000" and
    the link text for a link, "file" and the content for a regular file. OSError otherwise."""
    *dirs, last = rel.split("/")
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for d in dirs:
            nfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        st = os.stat(last, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            return "120000", os.fsencode(os.readlink(last, dir_fd=fd))
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{rel} is not a regular file")
        ffd = os.open(last, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(ffd, "rb") as f:
            return "file", f.read()
    finally:
        os.close(fd)


def _verify_snapshot(root, n, base, tree, objects=None):
    """Refuse a snapshot that differs from the worktree read again with no link followed.
    `git add` runs as the owner while sandbox processes may still run: one that swaps a file
    for a link to an owner file while git reads it would put that file in the snapshot, then
    the diff, then main (security audit, 2026-11-13). Qwen can't read owner files, so it can't
    make the re-read match."""
    _, _, wt = gitsafe.dirs(root, n)
    out = git_safe(root, n, "diff-tree", "-r", "-z", "--no-renames", base, tree, attrs=base,
                   objects=objects).stdout
    fields = out.split("\0")
    for meta, path in zip(fields[0::2], fields[1::2], strict=False):
        if not meta.startswith(":"):
            continue
        _, mode, _, sha, status = meta[1:].split(" ")
        if status.startswith("D") or mode == "160000":
            continue
        try:
            kind, data = _read_nofollow(str(wt), path)
        except OSError as e:
            raise GitError(f"{path} changed while mates read it ({e}); not taking this snapshot") from e
        if (kind == "120000") != (mode == "120000"):
            raise GitError(f"{path} changed while mates read it (file and link swapped); not taking this snapshot")
        args = ("hash-object", "--no-filters", "--stdin") if kind == "120000" else ("hash-object", "--path", path, "--stdin")
        if git_safe(root, n, *args, input=data, attrs=base).stdout.decode().strip() != sha:
            raise GitError(f"{path} changed while mates read it; not taking this snapshot")


def worktree_dirty(root, n):
    """Paths where Qwen worktree n differs from its HEAD (untracked included, `.mates/`
    left out); empty means clean."""
    head = git_safe(root, n, "rev-parse", "HEAD^{tree}").stdout.strip()
    tree = snapshot(root, n, "HEAD")  # the worktree's HEAD: a commit mates put there
    if tree == head:
        return []
    out = git_safe(root, n, "diff", "--name-only", "-z", "--no-renames", head, tree, attrs="HEAD").stdout
    return [p for p in out.split("\0") if p]


# --- launch ------------------------------------------------------------------------------

def _root():
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if r.returncode != 0:
        die("not in a git repo")
    return r.stdout.strip()


def _warm(root):
    """`qwen warm` in the background, so the model loads while the panes start."""
    try:
        subprocess.Popen([session._qwen(), "warm"], cwd=root, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        print(f"mates: qwen warm failed: {e}", file=sys.stderr)


def _runtime(root, warnings):
    """The runtime already built for HEAD's .mates/runtime.sh, or None. A launch never builds
    one: only `mates runtime --reason` runs an install (deliberate, and logged)."""
    try:
        if runtime.runtime_hash(root, "HEAD") is None:
            return None
        found = runtime.find_runtime(root, "HEAD")
    except (RuntimeError, OSError, fsutil.UnsafeDir) as e:
        warnings.append(f"mates: cannot read the runtime, panes start without it: {e}")
        return None
    if found is None:
        warnings.append("mates: .mates/runtime.sh is not built for HEAD; panes start without it "
                        "(the lead runs mates runtime --reason ...)")
        return None
    return str(found)


def _parse_launch(args):
    fresh = lead_only = False
    for i, a in enumerate(args):
        if a == "--":
            return fresh, lead_only, args[i + 1:]
        if a == "--fresh":
            fresh = True
        elif a == "--lead-only":
            lead_only = True
        else:
            die(f"launch: unknown argument {a!r} (usage: launch [--fresh] [--lead-only] [-- <claude args>])")
    return fresh, lead_only, []


def _even_stack(lead, ids, warnings):
    """Even the heights of the Qwen panes `ids` ((n, pane), top to bottom) in their column;
    a warning (panes too small for OpenCode) is appended to `warnings`."""
    if not ids:
        return
    try:
        resizes, warning = layout.even_qwen_panes({lead: "lead", **{p: n for n, p in ids}})
    except RuntimeError as e:
        resizes, warning = [], f"mates: could not even out the Qwen panes: {e}"
    for argv in resizes:
        layout._tmux(*argv)
    if warning:
        warnings.append(warning)


def _split_qwens(root, lead, plan, warnings):
    """Step 4: worktree, split, tag, release, for each planned pane top to bottom. Each
    split halves the bottom pane, so the column is evened after every one: otherwise the
    halves run out of rows before the panes do."""
    ids = []
    for q in plan["qwens"]:
        hit = session.find_pane(root, q["n"])
        if hit is not None:
            warnings.append(f"mates: Qwen pane {q['n']} is already open ({hit[0]}); left as it is")
            continue
        if ids:  # one repo's OpenCode panes share a database: two starting at once race for it
            time.sleep(PANE_STAGGER_S)
        session.ensure_worktree(root, q["n"])
        try:
            pane = layout.split(layout.split_qwen(lead, [p for _, p in ids], q["worktree"], q["cmd"]))
        except layout.NoRoom:
            warnings.append(f"mates: no room for Qwen pane {q['n']} and after; widen the window and run mates again")
            break
        session.tag_pane(pane, root, q["n"])
        release_pane(pane)
        ids.append((q["n"], pane))
        if len(ids) > 1:
            _even_stack(lead, ids, [])
    return ids


def _is_lead():
    """A `mates`-launched lead (MATES_LEAD=1) or any Claude Code session (Claude Code sets
    CLAUDECODE=1 for its tools; owner rule, 2026-11-16: Claude can start mates, whether Claude itself was
    started by mates or by hand). Not Wai's shell, not Qwen's OpenCode."""
    return os.environ.get("MATES_LEAD") == "1" or os.environ.get("CLAUDECODE") == "1"


def _claude_pid():
    """The pid of the claude process this command runs under (the nearest ancestor named
    claude), or None."""
    pid = os.getppid()
    while pid > 1:
        try:
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
            stat_ = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            return None
        if comm == "claude":
            return pid
        pid = int(stat_.rsplit(")", 1)[1].split()[1])  # field 4, after the (comm)
    return None


def followers(args):
    """Whether Claude followers may run now (usage.py): prints why; exit 0 on, 1 off."""
    _parser("followers", "mates followers").parse_args(args)
    h = usage.read()
    print(usage.report(h))
    return 0 if h["on"] else 1


def start(args):
    """Make this Claude session (started as plain `claude`, in tmux) the repo's mates lead:
    tag its pane, mark its window, save a state if there is none, start the idle-pane
    reaper, and print the lead prompt (lead.md, the lessons) for the session to follow."""
    _parser("start", "mates start").parse_args(args)
    pane = os.environ.get("TMUX_PANE") or die("mates needs tmux: start claude inside a tmux pane, then mates start")
    root = _lead_root()
    lead = session.find_lead(root)
    if lead and lead != pane:
        die(f"this repo already has a mates lead in tmux pane {lead}: work from that session, or close it first")
    claude = _claude_pid()
    if claude is None:
        die("mates start runs from a Claude Code session (no claude process above this one)")
    state = session.load(root) or session.new_state(root)
    session.tag_pane(pane, root, "lead")
    # bin/mates treats the lead as live while this claude runs, so it never restarts the pane
    # under the session (it would otherwise read a lead it did not start as one that exited)
    for argv in (("set-option", "-p", "-t", pane, "@mates-lead-pid", str(claude)),
                 ("set-option", "-w", "-t", pane, "@mates-window", session.repo_key(root))):
        r = subprocess.run([layout.TMUX, *argv], capture_output=True, text=True)
        if r.returncode != 0:
            die(f"tmux {' '.join(argv[:2])} {argv[4]} failed: {r.stderr.strip()}", 1)
    save_state(root, state)
    start_reaper(root)  # cli's name, so tests can patch it
    print(_lead_prompt())
    print(f"\nmates: this session is now the mates lead for {root}. Open a Qwen pane with `mates add`; "
          "the rules above apply from here on.")
    return 0


def _drop_open_tasks(root, old, warnings):
    """`launch --fresh` forgets every open task: keep each one's work on a ref and log it as
    escalated first, as discard does, so no task vanishes without a line (2026-11-17 review).
    launch's stdout is the lead's argv, so keep_work's message goes to stderr."""
    for q in old["qwens"]:
        task = q.get("task")
        if not task:
            continue
        try:
            if Path(q["worktree"]).exists():
                with contextlib.redirect_stdout(sys.stderr):
                    keep_work(root, q["n"], task)
            log_attempt(root, dict(q), "escalated")
        except (GitError, Unsafe, OSError, RuntimeError, subprocess.CalledProcessError) as e:
            warnings.append(f"mates: could not keep or log Qwen pane {q['n']}'s open task {task.get('id')} ({e})")


def launch(args):
    fresh, lead_only, claude_args = _parse_launch(args)
    lead = os.environ.get("TMUX_PANE") or die("launch runs in the lead's tmux pane (start it with bin/mates)")
    root = _root()
    old = session.load(root)
    warnings = []
    if lead_only:  # the window is live: restart only Claude, leave the Qwen panes and their state alone
        state = copy.deepcopy(old) if old else session.new_state(root)
        argv = _claude_argv(root, _claude_plan(state, root, old is not None and not fresh, warnings), claude_args)
    else:
        busy = loadguard.load_refusal()  # owner rule, 2026-11-29: no new Qwens if pressure is above 10%
        if busy is None:
            _warm(root)
        plan = launch_plan(old, root, fresh, claude_args, _runtime(root, warnings))
        state, argv = plan["state"], plan["claude_argv"]
        warnings += plan["warnings"]
        if busy is not None:  # the lead starts alone; its planned panes stay closed for mates add
            for q in plan["qwens"]:
                e = next((x for x in state["qwens"] if x["n"] == q["n"]), None)
                if e is not None:
                    e.update(closed=True, closed_load=True)
            plan["qwens"] = []
            warnings.append(f"mates: {busy}: no Qwen pane started (mates add opens one once the CPU is free)")
        if fresh and old:
            _drop_open_tasks(root, old, warnings)
            for q in old["qwens"]:
                if Path(q["worktree"]).exists():
                    try:
                        dirty = worktree_dirty(root, q["n"])
                    except (RuntimeError, subprocess.CalledProcessError) as e:
                        dirty = [f"(could not check: {getattr(e, 'stderr', None) or e})"]
                    if dirty:
                        warnings.append(f"mates: {q['worktree']} has work not merged, kept as it is: "
                                        + ", ".join(dirty))
        ids = _split_qwens(root, lead, plan, warnings)
        layout.restore_widths(lead, state.get("widths") or [])
        _even_stack(lead, ids, warnings)
    for w in warnings:
        print(w, file=sys.stderr)
    session.tag_pane(lead, root, "lead")
    r = subprocess.run([layout.TMUX, "set-option", "-w", "-t", lead, "@mates-window", session.repo_key(root)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        die(f"tmux set-option @mates-window failed: {r.stderr.strip()}", 1)
    save_state(root, state)
    start_reaper(root)  # closes Qwen panes unused for IDLE_CLOSE_S (one per repo, under a lock)
    sys.stdout.buffer.write(b"".join(a.encode() + b"\0" for a in argv))
    sys.stdout.flush()
    return 0


# --- delegation: helpers ---------------------------------------------------------------

LOG = Path.home() / ".claude" / "mates" / "log.jsonl"
TEXT_MAX = 2000  # Qwen's done/question text is cut here
WAIT_DEFAULT_S = 1800
WAIT_POLL_S = 2.0
STALL_S = 1800  # a pane that reads busy while OpenCode has written nothing for this long is stalled
SESSION_WAIT_S = 30  # send: how long to look for the OpenCode session row after the message
SESSION_POLL_S = 0.5
CHECK_TAIL = 20
CHECK_TIMEOUT_S = 1800  # a check still running after this is killed and fails ("timed out")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def shown(text):
    """Text Qwen wrote, safe to print for the lead: control characters (escape sequences,
    carriage returns, bells) become "?", so nothing rewrites the terminal or hides text."""
    return _CONTROL.sub("?", text)
# Task 0's input-box rule, read from OpenCode 1.19.5's TUI: an empty prompt shows the
# placeholder `Ask anything… "<example>"` (`Run a command… "…"` in shell mode, which is
# not empty input); typed text replaces it. Looked for on every visible line: a fresh
# session draws the box mid-pane, under the logo (seen in Wai's first real run). The
# opening quote of the example is part of the rule, so chat text that merely says
# "Ask anything..." does not count as an empty box.
INPUT_EMPTY = re.compile(r'Ask anything(…|\.\.\.) "')
# The footer while a reply runs: "esc interrupt", then "esc again to interrupt" once one Escape
# has armed the interrupt (the reply goes on until a second press).
ESCAPE_INTERRUPT = re.compile(r'esc\s+(?:again\s+to\s+)?interrupt')
SPIN_GLYPHS = re.compile(r"[⬝■]{4,}")
ESCAPE_AGAIN = re.compile(r'esc\s+again\s+to\s+interrupt')
PROTOCOL = ("done.md", "question.md")


class Unsafe(Exception):
    """Qwen's .mates folder or a protocol file is not what it should be (a link, a fifo)."""


def _lead_root():
    root = os.environ.get("MATES_ROOT") or _root()
    return str(Path(root).resolve())


def _int(s, what="N"):
    try:
        return int(s)
    except ValueError:
        die(f"{what} must be a pane number, not {s!r}")


def _load(root):
    state = session.load(root)
    if state is None:
        die("no mates state for this repo (run mates start from this Claude session, or start it with mates)")
    return state


def _qentry(state, n):
    for q in state["qwens"]:
        if q["n"] == n:
            return q
    die(f"there is no Qwen pane {n}")


def _tmux_out(*args):
    r = subprocess.run([layout.TMUX, *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"tmux {args[0]} failed: {r.stderr.strip()}")
    return r.stdout


def _change(root, n, fn, task_id=None):
    """Change entry n, and only it, under the state lock on the saved state as it is now.
    A command that works for minutes holds an old copy of the state: writing that copy back
    undid what other commands did meanwhile (2026-11-17 reviews), so a command writes only
    the fields it owns through here. With `task_id`, fn runs only while the entry's task is
    still that one."""
    def apply(st):
        e = next((x for x in st.get("qwens", []) if x["n"] == n), None)
        if e is None or (task_id is not None and (e.get("task") or {}).get("id") != task_id):
            return
        fn(e)
    session.update(root, apply)


def _find(root, state, q):
    """(pane_id, status) for entry q; a pane Wai closed is marked closed, in `state` and
    in the saved entry only (session.mark_closed: never while the lead pane is gone too)."""
    hit = session.find_pane(root, q["n"])
    if hit is None and session.mark_closed(state, q["n"]):
        session.update(root, lambda st: session.mark_closed(st, q["n"]))
    return hit


def _live_pane(root, state, q):
    """The pane id of entry q, refusing unless OpenCode runs in it now."""
    if q.get("closed"):
        if q.get("closed_idle"):
            die(f"Qwen pane {q['n']} was closed after {IDLE_CLOSE_S // 60} minutes unused (mates add opens it again)")
        if q.get("closed_load"):
            die(f"Qwen pane {q['n']} was not started: CPU pressure was high at launch (mates add opens it)")
        die(f"Qwen pane {q['n']} is closed (mates add opens one)")
    hit = _find(root, state, q)
    if hit is None:
        die(f"Qwen pane {q['n']} is gone" + ("; marked it closed (mates add opens one)" if q.get("closed") else ""))
    pane, status = hit
    if status == "failed":
        die(f"Qwen pane {q['n']} ({pane}) failed: qwen exited with an error; read the pane, then restart it")
    if _tmux_out("display", "-p", "-t", pane, "#{" + QWEN_LIVE + "}").strip() != "1":
        die(f"Qwen pane {q['n']} ({pane}) is not running qwen (no {QWEN_LIVE})")
    return pane


def _db(root):
    try:
        return session.opencode_db(root)
    except (OSError, subprocess.CalledProcessError) as e:
        die(f"cannot find the OpenCode sessions: {getattr(e, 'stderr', None) or e}")


PASTE_GRACE_S = 30  # after mates' own paste, the spinner takes a moment: the database counts
# A reply mid-step with no write for this long no longer reads busy without the spinner. A
# request can wait for the one shared model slot up to OpenCode's headerTimeout (3600 s in
# bin/qwen) writing nothing (2026-11-17: 30 min of queueing read as idle), so this is past it.
MID_REPLY_S = 3900
PANE_STAGGER_S = 5  # a launch starts a repo's panes this far apart (OpenCode's database race)
QWEN_TASK_CAP = 3  # at most this many open Qwen tasks machine-wide


def _open_qwen_tasks():
    """`<repo folder>:<n>` of every open lead task (not direct, pane not closed) in every
    repo's saved state."""
    out = []
    for f in sorted(Path(session.STATE_DIR).glob("*.json")):
        try:
            st = json.loads(f.read_text())
            name = Path(st["root"]).name
            out += [f"{name}:{q['n']}" for q in st.get("qwens") or []
                    if q.get("task") and not q["task"].get("direct") and not q.get("closed")]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def _box_border(lines):
    """Index of the input box's bottom border (`╹▀▀▀`, the last one on screen), or None."""
    return max((i for i, line in enumerate(lines) if line.lstrip().startswith("╹▀")), default=None)


def _footer(lines, border):
    """The footer under the input box, its lines joined: in a narrow pane the spinner wraps
    across two. Only the footer counts, so chat text that quotes the words does not."""
    return " ".join(lines[border + 1:] if border is not None else lines[-3:])


# OpenCode's side panel (session title, context, cost) stays open (owner rule, 2026-11-18: always have the
# right pane open for Qwen like now, taking priority over the chat window; ctrl+x b is the shortcut to open
# the panel if the pane is ever resized too small to have both). With the
# panel hidden, OpenCode 1.19.5 moves the context figure ("37.9K (5%)") into the footer. But a
# wide, short pane (168x26, 2026-11-18) shows the figure there with the panel open too, and then
# the panel's own last line, "• OpenCode 1.19.5", sits at the end of the same row: reading that
# as hidden pressed Ctrl+X B on every poll, and the panel flickered open and shut.
PANEL_HIDDEN = re.compile(r"\d+(?:\.\d+)?K \(\d")
PANEL_OPEN = re.compile(r"• OpenCode \d")


def _panel_hidden(footer):
    return bool(PANEL_HIDDEN.search(footer)) and not PANEL_OPEN.search(footer)


def ensure_panel(pane, lines):
    """Press Ctrl+X B when a chat shows with its side panel hidden; True if it pressed. The
    start screen (no chat yet) has no panel and is left alone."""
    border = _box_border(lines)
    if border is None or not _panel_hidden(_footer(lines, border)):
        return False
    _tmux_out("send-keys", "-t", pane, "C-x", "b")
    return True


def _spinner(lines, border):
    """OpenCode's spinner footer: its progress glyphs (a run of ⬝ and ■; the idle footer shows
    the folder there), or the words "esc interrupt" / "esc again to interrupt". The glyphs
    count on their own because a narrow pane wraps the words mid-word beside other columns
    (2026-11-17, 63 columns: "esc" / "interr" / "upt")."""
    footer = _footer(lines, border)
    return bool(SPIN_GLYPHS.search(footer) or ESCAPE_INTERRUPT.search(footer))


def _screen(pane):
    return _tmux_out("capture-pane", "-p", "-t", pane).splitlines()


def screen_busy(pane):
    """True when the spinner shows: OpenCode is working whatever the database says."""
    lines = _screen(pane)
    return _spinner(lines, _box_border(lines))


def _pane_started(pane):
    """When the process now in `pane` started (epoch s), or 0 when that cannot be read."""
    try:
        pid = int(_tmux_out("display", "-p", "-t", pane, "#{pane_pid}").strip())
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        boot = next(int(line.split()[1]) for line in Path("/proc/stat").read_text().splitlines()
                    if line.startswith("btime "))
        return boot + int(fields[19]) / os.sysconf("SC_CLK_TCK")  # field 22, starttime
    except (RuntimeError, ValueError, OSError, IndexError, StopIteration):
        return 0


def busy(q, db, pane, since=0, sid=None, lines=None):
    """The one busy rule (send, answer, check, wait). The spinner on screen means busy.
    Without it, with the input box on screen and mates' last paste over PASTE_GRACE_S old,
    busy means the chat is mid-reply in the database (session.opencode_mid_reply) by the
    OpenCode now in the pane and within MID_REPLY_S: a screen read can miss the spinner
    (human-music, 2026-11-16: wait said idle mid-reply), while a killed pane's unfinished
    reply or a stray write to an old session must not read busy. Right after a paste, or
    with no box on screen, the database rule decides (messages since `since`). `lines`: a
    capture of the pane just taken."""
    lines = _screen(pane) if lines is None else lines
    border = _box_border(lines)
    if _spinner(lines, border):
        return True
    paste = (q.get("task") or {}).get("paste_ts")
    if sid is None:
        sid = session.opencode_session(q["worktree"], db)
    if border is not None and not (paste and time.time() - paste < PASTE_GRACE_S):
        last = session.opencode_mid_reply(sid, db)
        return last is not None and time.time() - last < MID_REPLY_S and last >= _pane_started(pane)
    if sid is None and not since:
        return False  # no session yet and no paste to wait for
    return session.opencode_state(sid, db, since) == "busy"


def input_text(pane):
    """The text in the OpenCode input box of `pane`: "" when empty, else the ┃ rows above
    the box's status row (which sits on the box's bottom border), stripped and joined by
    newlines; None when the screen cannot be read as a box. A fresh session shows the
    placeholder (empty). A used one shows only blank rows. Past user messages higher up
    share the ┃ gutter but end at a blank line."""
    lines = _tmux_out("capture-pane", "-p", "-t", pane).splitlines()
    if any(INPUT_EMPTY.search(line) for line in lines):
        return ""
    border = _box_border(lines)
    # Only the box's own columns: a wide pane prints a side column (path, branch) past the end of the border.
    end = len(lines[border].rstrip()) if border is not None else 0
    if border is None or border < 1 or not lines[border - 1][:end].lstrip().startswith("┃"):
        return None
    rows = []
    for line in reversed(lines[:border - 1]):  # up from the status row
        s = line[:end].lstrip()
        if not s.startswith("┃"):
            break
        rows.append(s[1:].strip())
    if not rows:
        return None
    return "\n".join(reversed(rows)).strip()


def input_empty(pane):
    """True when the OpenCode input box in `pane` holds no typed text. An unreadable screen
    reads as not empty (fail closed: never paste over what Wai is typing)."""
    return input_text(pane) == ""


BOX_TEXT_SHOWN = 2000  # characters of the box's text a refusal prints
BSPACE_MARGIN = 20  # extra Backspaces past the text: the rows may hide spaces and newlines
BSPACE_CHUNK = 200  # keys per tmux send-keys call


# A chat squeezed by OpenCode's side panel (owner rule, 2026-11-18: close the pane, send the work, then
# reopen the pane): the panel keeps about 44 columns and the chat shrinks, and under CHAT_MIN columns the
# input box cannot be read (its placeholder is cut and reads as typed text). _box_guard then
# closes the panel (Ctrl+X B) for this command; send and answer reopen it when they finish.
CHAT_MIN = 30
PANEL_REDRAW_S = 0.6
_PANELS_CLOSED = set()


def _chat_squeezed(lines):
    border = _box_border(lines)
    if border is None or _panel_hidden(_footer(lines, border)):
        return False  # no chat on screen, or its panel is already hidden
    return len(lines[border].strip()) < CHAT_MIN


def _focus_lead():
    """Make the lead the active pane of its window: the tmux tab shows the active pane's title
    (owner rule, 2026-11-18: after using a Qwen pane, always refocus the Leader pane so the tmux titles are
    accurate). It never switches the window Wai is looking at."""
    with contextlib.suppress(Exception):
        lead = session.find_lead(_lead_root())
        if lead:
            _tmux_out("select-pane", "-t", lead)


def _reopening_panels(fn):
    """send and answer: reopen any panel _box_guard closed, then refocus the lead, however the
    command ends."""
    def run(args):
        try:
            return fn(args)
        finally:
            for pane in sorted(_PANELS_CLOSED):
                with contextlib.suppress(RuntimeError):
                    _tmux_out("send-keys", "-t", pane, "C-x", "b")
            _PANELS_CLOSED.clear()
            _focus_lead()
    run.__name__, run.__doc__ = fn.__name__, fn.__doc__
    return run


def _box_guard(n, pane, clear):
    """Die unless the input box of Qwen pane n is empty. With `clear`, delete its text first
    (Backspace presses, as a typist would: OpenCode's kill-line and select-all keys are
    version-dependent and Ctrl-C quits an empty prompt, while Backspace works the same on
    every version and the e2e fake) and refuse if it is still not empty. Without, refuse
    with the text, so the lead can carry what matters and run again with --clear-box.
    A chat squeezed by the side panel gets the panel closed first (send and answer reopen it)."""
    if pane not in _PANELS_CLOSED and _chat_squeezed(_screen(pane)):
        _tmux_out("send-keys", "-t", pane, "C-x", "b")
        _PANELS_CLOSED.add(pane)
        time.sleep(PANEL_REDRAW_S)
    text = input_text(pane)
    if text == "":
        return
    if text is not None and clear:
        left = len(text) + BSPACE_MARGIN
        while left > 0:
            k = min(left, BSPACE_CHUNK)
            _tmux_out("send-keys", "-t", pane, *["BSpace"] * k)
            left -= k
        if input_empty(pane):
            return
        die(f"Qwen pane {n} still has text in its input box after --clear-box; not pasting over it")
    if text is None:
        die(f"Qwen pane {n}: the input box cannot be read (not pasting over what may be typed); try again")
    die(f"Qwen pane {n} has text in its input box (Wai may be typing); not pasting over it. "
        f"Its text:\n{shown(text)[:BOX_TEXT_SHOWN]}\n"
        "Carry anything that matters into your own message, then run the same command again "
        "with --clear-box to delete the text and send. Do not wait on it.")


def paste(pane, text):
    """Deliver `text` to `pane` as one message: load a buffer, paste it bracketed
    (and delete it), then Enter (Task 0's measured recipe)."""
    buf = f"mates-{pane.lstrip('%')}"
    for args, inp in ((("load-buffer", "-b", buf, "-"), text),
                      (("paste-buffer", "-p", "-d", "-b", buf, "-t", pane), None),
                      (("send-keys", "-t", pane, "Enter"), None)):
        r = subprocess.run([layout.TMUX, *args], input=inp, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"tmux {args[0]} failed: {r.stderr.strip()}")


def _message(text, worktree):
    return f"[from Claude] {text}\n{ASK_SUFFIX.format(worktree=worktree)}"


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
        raise Unsafe(f"{p} is not a plain folder ({e.strerror})") from e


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
            raise Unsafe(f".mates/{name} cannot be read safely ({e.strerror})") from e
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise Unsafe(f".mates/{name} is not a plain file")
            data = os.read(fd, TEXT_MAX * 4)
        finally:
            os.close(fd)
    finally:
        os.close(d)
    return data.decode("utf-8", "replace").strip()[:TEXT_MAX], st.st_mtime


def clear_protocol(wt):
    d = _mates_fd(wt)
    if d is None:
        return
    try:
        for name in PROTOCOL:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name, dir_fd=d)  # a link itself is removed, never its target
    finally:
        os.close(d)


def _unsafe(fn, *args):
    try:
        return fn(*args)
    except Unsafe as e:
        die(f"refusing: {e}")


def _lead_head(root):
    return git_lead(root, "rev-parse", "HEAD").stdout.strip()


def _keep(root, n, commit):
    """Point a new `refs/mates/discarded/<n>-<ts>` at `commit`; returns the ref."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for i in range(100):
        ref = f"refs/mates/discarded/{n}-{stamp}" + (f"-{i}" if i else "")
        if git_lead(root, "update-ref", ref, commit, "", check=False).returncode == 0:  # create only
            return ref
    raise GitError(f"cannot create a refs/mates/discarded/{n}-{stamp} ref")


def _snapshot_commit(root, n, base, tree, why):
    return git_lead(root, "commit-tree", tree, "-p", base, "-m", f"mates qwen-{n}: {why}").stdout.strip()


def _reset_worktree(root, n, branch, commit):
    """Put Qwen worktree n on `branch` at `commit`: tracked files as in `commit`, the
    worktree's own index matching, and untracked files outside `.mates/` removed
    (ignored ones stay). Callers keep a snapshot first if anything there matters."""
    _, admin, _ = gitsafe.dirs(root, n)
    idx = admin / "index"
    git_safe(root, n, "read-tree", "HEAD", index=idx, attrs=commit)  # so reset deletes only files HEAD tracks
    git_safe(root, n, "symbolic-ref", "HEAD", f"refs/heads/{branch}", index=idx, attrs=commit)
    git_safe(root, n, "reset", "-q", "--hard", commit, index=idx, attrs=commit)
    git_safe(root, n, "clean", "-fdq", "--", ".", ":!.mates", index=idx, attrs=commit)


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
        r = subprocess.run([session._qwen(), "host"], capture_output=True, text=True, timeout=10)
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
    tokens = compactions = last = None
    try:  # every session in the worktree: a pane restart or a lost session id still counts
        tokens, compactions, last = session.opencode_usage(entry["worktree"], session.opencode_db(root),
                                                           t["attempt_ts"])
    except (OSError, subprocess.CalledProcessError, sqlite3.Error) as e:
        print(f"mates: cannot read Qwen's tokens: {e}", file=sys.stderr)
    # finish: Qwen's last reply in this attempt; with none (Wai's own work), now
    rec = {"worker_wall_s": round(max(0.0, (last or now) - t["attempt_ts"]), 1), "worker_tokens": tokens,
           "compactions": compactions, "answered_by": answered_by()}
    state = session.load(root) or {}
    # the lead's work on this attempt: since the send (lead_since is set there), split by kind
    rec.update(session.lead_cost_fields(session.transcript_path(root, state), entry["n"],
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
            "red_on_base": t.get("red_on_base"), "base": t.get("base"), "lead_moved": gitsafe.lead_moved(root, t.get("base")),
            "questions": t.get("questions") or [], "updates": t.get("updates") or [], **_costs(root, entry, t)}
    if qwen_share is not None:
        rec["qwen_share"] = qwen_share
    if cause is not None:
        rec["cause"] = cause
    if not rec["flags"] and outcome != "accepted" and t.get("base"):
        # An attempt that ends before `mates diff` ran (sent back, escalated, failed) still gets its
        # guard flags, from the worktree as it is (the retro for 11-17: one left 4 scratch files at
        # the repo root and logged flags: []; Wai said yes to this). Never fails the log line.
        with contextlib.suppress(Exception):
            rec["flags"] = _snapshot_diff(root, entry["n"], t)[4]
    logrec.write(LOG, rec)


MAX_ATTEMPTS = 2  # lead.md: two failed attempts, then the lead does the task itself


def _remind(n, task):
    if task["attempts"] >= MAX_ATTEMPTS:
        print(f"mates: this is attempt {task['attempts']} on this task, the last; if it fails, "
              f"mates discard {n} --share P and do it yourself", file=sys.stderr)


def _parser(name, usage):
    return argparse.ArgumentParser(prog=f"mates {name}", usage=usage)


merge, sync, discard, keep_work, stop_pane, commit_subject = (
    landing.merge, landing.sync, landing.discard, landing.keep_work,
    landing.stop_pane, landing.commit_subject)
_qwen_live = landing._qwen_live
_rmtree, _unpacked, _check_args, _sweep_checks, run_check, check = (review._rmtree, review._unpacked,
        review._check_args, review._sweep_checks, review.run_check, review.check)
_diff_parts, _binary_paths, _snapshot_diff, diff = (review._diff_parts, review._binary_paths,
        review._snapshot_diff, review.diff)
DIFF_PART_CHARS = review.DIFF_PART_CHARS

COMMANDS = {"launch": launch, "retro": restarts.retro, "send": _reopening_panels(delegate.send), "wait": delegate.wait,
            "answer": _reopening_panels(delegate.answer),
            "check": check, "diff": diff, "merge": merge, "sync": sync, "discard": discard, "add": panes.add,
            "remove": panes.remove, "list": panes.list_, "log": panes.log,
            "log-route": panes.log_route, "runtime": restarts.runtime_cmd, "restart": restarts.restart_cmd,
            "parallel": restarts.parallel_cmd, "reap": reaper.reap, "start": start, "followers": followers}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        die("usage: cli.py <command> ...")
    cmd, args = argv[0], argv[1:]
    if cmd not in OPEN_COMMANDS and not _is_lead():
        die(f"`mates {cmd}` runs only from a Claude session (CLAUDECODE=1) or the mates lead (MATES_LEAD=1)")
    if cmd not in COMMANDS:
        die(f"unknown command {cmd!r}")
    try:
        return COMMANDS[cmd](args)
    except GitError as e:  # exit 3: 1 means wait's timeout, which a lead's loop reruns
        die(f"git failed: {e}", 3)
    except RuntimeError as e:  # tmux failures (paste, display, capture-pane)
        die(str(e), 3)
    except sqlite3.Error as e:  # a safety net: Qwen controls OpenCode's database; readers handle it themselves
        die(f"cannot read OpenCode's database: {e}", 3)


# Moved to restarts.py, reaper.py, landing.py, review.py, and delegate.py; kept reachable as cli.<name> (tests patch some here).
restart_cmd, runtime_cmd, parallel_cmd, retro = restarts.restart_cmd, restarts.runtime_cmd, restarts.parallel_cmd, restarts.retro
_refuse_narrow = restarts._refuse_narrow  # send and answer use it
reap, start_reaper, reaper_lock = reaper.reap, reaper.start_reaper, reaper.reaper_lock
_newest_message_time = reaper._newest_message_time  # a test reads it
send = _reopening_panels(delegate.send)
wait = delegate.wait
answer = _reopening_panels(delegate.answer)
cap_lock_path, sent_path, wait_lock_path, _notify, _stamp_idle, _send_guards, _cap_message = (
    delegate.cap_lock_path, delegate.sent_path, delegate.wait_lock_path, delegate._notify,
    delegate._stamp_idle, delegate._send_guards, delegate._cap_message)
_log_started, _log_sent, _reserve_task, _patch_task, _quiet_s = (
    delegate._log_started, delegate._log_sent, delegate._reserve_task, delegate._patch_task, delegate._quiet_s)
NOTIFY_PRIORITY = delegate.NOTIFY_PRIORITY

if __name__ == "__main__":
    sys.exit(main())
