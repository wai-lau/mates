"""Launch and start, the Qwen pane wrapper (qwen_cmd) and the launch plan (no tmux, no git)."""
import contextlib
import copy
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import autoclose
import boots
import cli
import fsutil
import layout
import leadprice
import logremind
import session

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
              'else tmux set-option -p -t "$TMUX_PANE" allow-passthrough off 2>/dev/null; '  # no drawing past the pane
              f'cd {shlex.quote(str(worktree))} && tmux set-option -p -t "$TMUX_PANE" {cli.QWEN_LIVE} 1 && '
              f'{" ".join(run)}; rc=$?; fi; '
              f'tmux set-option -p -u -t "$TMUX_PANE" {cli.QWEN_LIVE}; '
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


def _lead_prompt():
    files = list(cli.LEAD_PROMPT)
    private = Path.home() / ".claude" / "private.md"
    if os.access(private, os.R_OK):
        files.append(private)
    return b"".join(f.read_bytes() for f in files).decode("utf-8", "replace").rstrip("\n")  # as "$(cat ...)"


def _claude_plan(st, root, restore, warnings, names=()):
    """claude's arguments for its conversation: the one of `root` that has the saved title or, when
    the owner renamed it, one of `names`; else a new one."""
    sid, last = None, autoclose.reopened(root)
    if restore:
        sid = (last or session.claude_session(root, st["claude_title"], *names)
               or st.get("claude_session"))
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
    """The Qwen panes a launch opens. None by default: the lead opens one with `mates add`
    when it has a task for it (owner decision, 2026-12-10: no Qwen pane at launch). A restore
    reopens only the panes that hold an open task, so that task's pane comes back; the
    rest stay closed in the state, for `mates add` to reuse."""
    entries = []
    for q in st["qwens"]:
        if restore and not q.get("closed") and q.get("task"):
            entries.append(q)
            continue
        if not restore:
            q["task"] = None  # launch has kept each open task's work and logged it (_drop_open_tasks)
            q["opencode_session"] = None
        q["closed"] = True
    if not entries:
        return []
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


def _claude_argv(root, session_args, claude_args, role="MATES_LEAD=1", prompt=None,
                 hooks=None):
    # Prompt bar = title colour: bin/mates names a theme of its own (MATES_PANE_THEME, like the
    # claude() wrapper in ~/.zshrc does), which ~/.claude/statusline-command.sh recolours.
    theme = _pane_theme()
    extra = ({"theme": f"custom:{theme}"} if theme else {}) | (hooks or {})
    if role == "MATES_LEAD=1":  # not The Envoy, which logs no work
        extra |= logremind.settings()
    settings = ["--settings", json.dumps(extra)] if extra else []
    # MIMALLOC_PURGE_HOLES=0: Claude Code's Bun 1.4.4 segfaulted in its allocator's idle "purge
    # holes" step after hours (Spire, 2026-11-18, exit 139: mi_page_holes_madvisable from the
    # mimalloc scavenger); Bun's mimalloc 3.6.0 reads this switch, and it turns off only that step
    # (Wai said yes to trying it). bin/mates still resumes a lead that crashes.
    return ["env", "-u", "ANTHROPIC_API_KEY", role, f"MATES_ROOT={root}", "MIMALLOC_PURGE_HOLES=0",
            cli._claude(), *settings,
            *session_args, "--append-system-prompt", prompt or _lead_prompt(), *claude_args]


def _root():
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if r.returncode != 0:
        cli.die("not in a git repo")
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
    import runtime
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
            cli.die(f"launch: unknown argument {a!r} (usage: launch [--fresh] [--lead-only] [-- <claude args>])")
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
            time.sleep(cli.PANE_STAGGER_S)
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
    """Whether one more Claude follower may start now (usage.py, less the followers open in every
    repo: panes.follower_slots): prints why; exit 0 yes, 1 no."""
    import overline
    import ownwork
    import panes
    import usage
    cli._parser("followers", "mates followers").parse_args(args)
    root = os.environ.get("MATES_ROOT")
    h = panes.follower_slots(usage.read(), root=root)
    if h.get("own"):  # so that no slice over its share takes the slot first
        ownwork.asks(os.environ.get("CLAUDE_CODE_SESSION_ID"))
    reviews, mine = overline.says(h), (h.get("reviews") or {}).get("mine")
    print((reviews if mine else "") + usage.report(h) + usage.whose(h) + ("" if mine else reviews)
          + usage.CLOUD)
    return 0 if h["on"] and h.get("followers", 0) > 0 else 1


def start(args):
    """Make this Claude session (started as plain `claude`, in tmux) the repo's mates lead:
    tag its pane, mark its window, save a state if there is none, start the idle-pane
    reaper, and print the lead prompt (lead.md, the lessons) for the session to follow."""
    cli._parser("start", "mates start").parse_args(args)
    pane = os.environ.get("TMUX_PANE") or cli.die("mates needs tmux: start claude inside a tmux pane, then mates start")
    root = cli._lead_root()
    lead = session.find_lead(root)
    if lead and lead != pane:
        cli.die(f"this repo already has a mates lead in tmux pane {lead}: work from that session, or close it first")
    claude = cli._claude_pid()
    if claude is None:
        cli.die("mates start runs from a Claude Code session (no claude process above this one)")
    state = session.load(root) or session.new_state(root)
    session.tag_pane(pane, root, "lead")
    # bin/mates treats the lead as live while this claude runs, so it never restarts the pane
    # under the session (it would otherwise read a lead it did not start as one that exited)
    for argv in (("set-option", "-p", "-t", pane, "@mates-lead-pid", str(claude)),
                 ("set-option", "-w", "-t", pane, "@mates-window", session.repo_key(root))):
        r = subprocess.run([layout.TMUX, *argv], capture_output=True, text=True)
        if r.returncode != 0:
            cli.die(f"tmux {' '.join(argv[:2])} {argv[4]} failed: {r.stderr.strip()}", 1)
    cli.save_state(root, state)
    cli.start_reaper(root)  # cli's name, so tests can patch it
    boots.log_restart(root)
    print(_lead_prompt())
    print(f"\nmates: this session is now the mates lead for {root}. Open a Qwen pane with `mates add`; "
          "the rules above apply from here on.")
    return 0


def _drop_open_tasks(root, old, warnings):
    """`launch --fresh` forgets every open task: keep each one's work on a ref and log it as
    escalated first, as discard does, so no task vanishes without a line (2026-11-17 review).
    launch's stdout is the lead's argv, so keep_work's message goes to stderr."""
    import landing
    for q in old["qwens"]:
        task = q.get("task")
        if not task:
            continue
        try:
            if Path(q["worktree"]).exists():
                with contextlib.redirect_stdout(sys.stderr):
                    landing.keep_work(root, q["n"], task)
            cli.log_attempt(root, dict(q), "escalated")
        except (cli.GitError, cli.Unsafe, OSError, RuntimeError, subprocess.CalledProcessError) as e:
            warnings.append(f"mates: could not keep or log Qwen pane {q['n']}'s open task {task.get('id')} ({e})")


def launch(args):
    import ceo
    if args[:1] in (["-h"], ["--help"]):
        usage = "mates launch [--fresh] [--lead-only] [-- <claude args>]"
        cli._parser("launch", usage).parse_args(args)
    if ceo.is_root(os.getcwd()):
        return ceo.start(args)
    fresh, lead_only, claude_args = _parse_launch(args)
    lead = os.environ.get("TMUX_PANE") or cli.die("launch runs in the lead's tmux pane (start it with bin/mates)")
    root = _root()
    old = session.load(root)
    warnings = []
    if lead_only:  # the window is live: restart only Claude, leave the Qwen panes and their state alone
        state = copy.deepcopy(old) if old else session.new_state(root)
        argv = _claude_argv(root, _claude_plan(state, root, old is not None and not fresh, warnings), claude_args)
    else:
        import loadguard
        # owner rule, 2026-12-13: no new Qwens without room for them
        busy = loadguard.load_refusal()
        # this repo runs Qwen whenever it needs (owner, 2026-12-13), save in the hold-off after a
        # low-memory unload (owner, 2026-12-22)
        if loadguard.qwen_always(root) and loadguard.recent_unload() is None:
            busy = None
        plan = launch_plan(old, root, fresh, claude_args, _runtime(root, warnings))
        if busy is None and plan["qwens"]:
            _warm(root)
        state, argv = plan["state"], plan["claude_argv"]
        warnings += plan["warnings"]
        if busy is not None:  # the lead starts alone; its planned panes stay closed for mates add
            for q in plan["qwens"]:
                e = next((x for x in state["qwens"] if x["n"] == q["n"]), None)
                if e is not None:
                    e.update(closed=True, closed_load=True)
            plan["qwens"] = []
            warnings.append(f"mates: {busy}: no Qwen pane started "
                            "(mates add opens one once there is room)")
        if fresh and old:
            _drop_open_tasks(root, old, warnings)
            for q in old["qwens"]:
                if Path(q["worktree"]).exists():
                    try:
                        dirty = cli.worktree_dirty(root, q["n"])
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
        cli.die(f"tmux set-option @mates-window failed: {r.stderr.strip()}", 1)
    cli.save_state(root, state)
    cli.start_reaper(root)  # closes Qwen panes unused for IDLE_CLOSE_S (one per repo, under a lock)
    boots.log_restart(root)
    sys.stdout.buffer.write(b"".join(a.encode() + b"\0" for a in argv))
    sys.stdout.flush()
    return 0
