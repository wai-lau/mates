# mates architecture

mates runs a Claude Code session, the lead, in the left tmux pane, with
local Qwen workers in panes stacked on its right. Each Qwen pane runs OpenCode
(a terminal coding agent) on a private Ollama server, inside a bubblewrap
(`bwrap`) sandbox, in its own git worktree. The lead hands Qwen tasks that a
check can prove, checks and reads what comes back, and merges it. Wai can type
into any pane herself.

This file describes the code as of main at `7a1c3fb` (2026-12-26). Each mechanism names the
`file:function` (or constant) that implements it, so you can check it. Where
this file and the code disagree, the code is right.

Contents:

1. [Purpose, goals and trust boundaries](#1-purpose-goals-and-trust-boundaries)
2. [Components and processes](#2-components-and-processes)
3. [A task's lifecycle](#3-a-tasks-lifecycle)
4. [State and files](#4-state-and-files)
5. [Routing](#5-routing)
6. [The learning loop](#6-the-learning-loop)
7. [Where to look next](#7-where-to-look-next)

## 1. Purpose, goals and trust boundaries

### Goals

Wai's goals for mates, in order:

1. PII security. No personal data or secrets reach a sandbox, and nothing
   Qwen writes runs as Wai until the lead has checked and read it.
2. Output fidelity. Work merges only when a check the lead wrote passes on
   exactly the tree the lead read.
3. Cost saving. Qwen's tokens use none of Wai's Claude usage, so the lead
   sends work to Qwen whenever handing it off costs less than doing it,
   except while Claude usage is plentiful ([section 5](#5-routing)).

| Goal | Mainly enforced by |
|---|---|
| PII security | `bin/qwen:run_sandboxed`, `bin/qwen-relay`, `mates/gitsafe.py:git_safe`, `mates/runtime.py:_bwrap_argv`, `mates/tasklog.py:read_protocol` |
| Output fidelity | `mates/delegate.py:send` (the check must fail on the base), `review.py:check`, `diff`, `landing.py:merge`; `mates/guard.py:guard_flags` |
| Cost saving | the routing rules in `mates/lead.md`, `mates/cli.py:QWEN_TASK_CAP`, `mates/usage.py:headroom`, the cost fields of the audit log (`mates/tasklog.py:_costs`) |

### The four zones

Everything mates does runs in one of four places.

| Zone | Started by | What runs there | What it sees | Ways out |
|---|---|---|---|---|
| Wai, no sandbox | Wai, `bin/mates`, systemd | the lead (`claude`), every `mates` command, all git on the lead repo and the worktrees, the reaper, the outside ends of the relays, the private Ollama server, the daily retro | everything Wai can | normal |
| Qwen sandbox | `bin/qwen` (`run_sandboxed` with a server) | OpenCode and every tool call Qwen makes | its worktree (read-write), the shared git dir (read-only), `/usr`, the OpenCode binary, a fresh home, the runtime and proof files (read-only), this repo's OpenCode state | the model relay and the clipboard relay |
| Check sandbox | `qwen exec`, called by `mates/review.py:run_check` | the check command | one unpacked snapshot at `/work/check`, `/usr`, a fresh home, the runtime and proof files (read-only) | none |
| Runtime build sandbox | `mates/runtime.py:_build` | `.mates/runtime.sh` | the script, the lockfiles it names (read from a commit), the runtime folder it fills, `/usr`, `uv` | the egress proxy |

Each sandbox starts with `--unshare-all` (its own empty network, process and
user namespaces), `--clearenv` (no environment) and an empty tmpfs `/home`. In the two
charts below everything outside a box, but for the registries, runs as Wai. The Qwen sandbox:

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false},
  "themeCSS": ".edgeLabel rect {opacity: 1}"}}%%
flowchart TD
    cli["mates commands"]
    subgraph qs["Qwen sandbox"]
        oc["OpenCode with Qwen"]
        wt[("Worktree, read-write")]
    end
    relayout["qwen-relay out"]
    relayclip["qwen-relay clip"]
    ollama["Private Ollama server"]
    clip["Clipboard"]
    cli -- "paste through tmux" --> oc
    oc --> wt
    wt -- "snapshot, verified" --> cli
    oc -- "chat API only" --> relayout --> ollama
    oc -- "text, write-only" --> relayclip --> clip
```

The other two sandboxes hold no model. A check has no way out at all; a runtime build reaches only
the package registries:

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false},
  "themeCSS": ".edgeLabel rect {opacity: 1}"}}%%
flowchart TD
    cli["mates commands"]
    repo[("Lead repo and its git")]
    subgraph cs["Check sandbox"]
        chk["Check command on a snapshot copy"]
    end
    subgraph bs["Runtime build sandbox"]
        build["runtime.sh and its lockfiles"]
    end
    relayegress["qwen-relay egress"]
    reg(("Package registries"))
    cli -- "merge" --> repo
    cli -- "unpacked snapshot" --> chk
    repo -- "files from a commit" --> build
    build -- "HTTPS on port 443" --> relayegress --> reg
```

### What may cross

Into the Qwen sandbox:

- The worktree comes in read-write and the repo's shared git dir read-only.
  `mates/launch.py:qwen_cmd` always sets `QWEN_GIT_RO=1`, so `bin/qwen:run_sandboxed`
  binds the whole git dir and the worktree's `.git` file read-only. `git status`
  and `git diff` work; add, commit, ref and object writes fail. `.git/hooks` and
  `.git/config` are read-only even without it.
- The sandbox home gets copies of the files listed in `~/.config/qwen/copy-in`
  (by default `~/.gitconfig` and the global git ignore file), with secret paths
  refused (`bin/qwen-home.sh:make_home`, `bin/qwen-repo.sh:refuse_secret`).
- Qwen reads two short digests, one of `~/.claude/CLAUDE.md` and one of the
  repo's committed `CLAUDE.md`. A no-tools `claude -p` outside the sandbox
  writes each one once per change of its source, and they are cached in
  `~/.config/qwen/digests/` (`bin/qwen-home.sh:stage_digests`, `digest`). The prompt in
  `bin/qwen-digest-prompt.md` keeps only code rules and drops people and
  workflow.
- The runtime and the proof files come in read-only (`QWEN_RUNTIME`,
  `QWEN_PROOFS`; see [section 4](#4-state-and-files)). So does a pane's brief folder, at
  `/opt/mates-brief` (`QWEN_BRIEF`): the lead's brief, its model and that model's prices, for
  OpenCode's side panel.
- The lead's messages arrive as tmux pastes (`mates/screen.py:paste`).

Out of the Qwen sandbox:

- Model requests go through a relay pair. Inside, `qwen-relay in` listens on
  `127.0.0.1:11434` and forwards to a unix socket; outside, `qwen-relay out`
  passes only `POST /v1/chat/completions`, `GET /v1/models`, `GET /api/version`
  and `GET /api/tags` (`bin/qwen-relay:MODEL_ROUTES`, `model_request`). It takes
  one request per connection, read in full first, with no chunked bodies and at
  most 64 MiB, and it forwards only to a listener this account owns (the
  accepted socket's uid in `/proc/net/tcp`, `peer_uid`), so another account
  that takes Ollama's port after a server stop gets no chats. Anything else gets 403: `/api/pull`, for example, would make
  Wai's Ollama fetch from whatever host a model name names.
- Clipboard text goes out, and nothing comes back. `xclip` inside is
  `bin/qwen-clip`, which sends its stdin over a socket and refuses `xclip -o`.
  Outside, `qwen-relay clip` cuts the text at 1 MiB, removes control, bidi and
  zero-width characters (so a paste into a terminal cannot hide or run
  anything), and hands it to `pbcopy` (`bin/qwen-relay:clip_text`).
- Files in the worktree reach Wai's side only through mates' own git (the
  verified snapshot) and the protocol files, which mates reads without following
  links.
- OpenCode writes rows to its sqlite database, which mates opens read-only
  (`mates/session.py:_ro`). Qwen can rewrite that file, so every read has a 5 s
  budget (a sqlite progress handler aborts the query), is `query_only`, and needs
  real `session`, `message` and `part` tables (a view or a corrupt file is
  refused). A failed read is a `sqlite3.Error`: state reads as no database
  (the clock decides), mid-reply and `auto_continued` say no, `opencode_session`
  says none, the reaper leaves the pane alone, and costs print a note.

Out of the check sandbox: its exit status and output, nothing else. mates
prints the output with control characters shown as `?` (`mates/cli.py:shown`).

Out of the runtime build sandbox: HTTPS `CONNECT` tunnels through
`qwen-relay egress`, only to port 443 of `pypi.org`, `files.pythonhosted.org`,
`registry.npmjs.org`, `cdn.playwright.dev`,
`playwright.download.prss.microsoft.com`, `proxy.golang.org`, `sum.golang.org`
and `storage.googleapis.com` (exact names, no subdomains; the last is where
Go's proxy sends every download). The name
is resolved outside and the tunnel goes only to a public address, so a name
that resolves to loopback or the LAN never connects (`bin/qwen-relay:egress`,
`REGISTRIES`, `public_addr`). Each tunnel, allowed or refused, is a line in
the build log. Adding a registry means changing the code.

### What never crosses

- Wai's home. `/home` is an empty tmpfs in every sandbox, holding a fresh `/home/qwen` (or
  `/home/build`) and only what is mounted on purpose, such as the worktree.
  `bin/qwen-repo.sh:forbidden_dir` refuses to mount `/`, `$HOME` or any folder above it.
- Secrets. `~/.ssh`, `~/.gnupg`, `~/.secrets`, `~/.claude`, `~/.config/gh`,
  `.env*`, `*.pem`, `*.key` and `.credentials*` are refused as copy-in files and
  as runtime or proof folders (`bin/qwen-repo.sh:refuse_secret`).
- The machine's account list. The Qwen sandbox's `/etc/passwd` and `/etc/group`
  name only `qwen` (`run_sandboxed`), not the host's accounts.
- Unbounded resources. A Qwen or check sandbox runs in a systemd user scope capped at 16 GB
  of memory and 8,192 processes (`QWEN_MEM_MAX`, `QWEN_TASKS_MAX`), so a runaway
  process or a fork bomb cannot take the machine. It runs without the cap where systemd
  cannot make a scope. A runtime build has only its 1800 s time limit.
- The outer terminal. A Qwen pane turns tmux `allow-passthrough` off before qwen
  starts (`launch.py:qwen_cmd`), so nothing in the pane draws past it.
- The environment and its tokens. Every sandbox starts from `--clearenv`. The
  lead, the digest call and the retro run with `ANTHROPIC_API_KEY` removed:
  they use Wai's Claude subscription login, which stays outside.
- Any network traffic beyond the relays above, in every sandbox mates starts. The one exception
  is `qwen` that Wai runs herself (no `QWEN_ROOT`): its agent, `qwen shell` and `qwen
  sandbox-test` also get the web (owner rule, 2026-11-18: a Qwen she starts on her own gets
  network access, and make it as safe as possible). The sandbox keeps its own empty network;
  HTTPS goes through one more socket to `qwen-relay egress --web`, which tunnels to port 443 of
  any public address, so loopback services, the LAN, the WSL host and Ollama's raw API stay out.
  Every tunnel is logged to `~/.local/state/qwen/web.log`. Secret-looking files in the mount
  (`.env*`, keys, `.netrc`, `.npmrc`, `.pypirc`) and every git-ignored path read as empty
  (`bin/qwen-ignored`; ignored folders become empty and read-only), except tool folders:
  virtualenvs (any folder with `pyvenv.cfg`), `node_modules` and build output. `node_modules` is
  not searched for secret-looking files. Names alone miss too much: secrets and personal files
  often sit under plain names. Owner-run folders (`.claude`, `.mates`) are read-only, git remote
  credentials are blanked (`bin/qwen-mask.sh`), and web fetch is on. Ignored folders are
  read-only, and those listed in `~/.config/qwen/keep` stay visible (read-only in the copy
  below). Qwen asks the repo's lead for one (never Wai) by appending to `/run/qwen/requests.md`
  (one file per repo in `~/.local/state/qwen/requests/`); lead commands remind the lead, and
  `mates requests` shows and clears them (`mates/leadrequests.py`). `qwen exec` stays offline.
  With the web, the agent and `qwen shell` never touch the checkout (owner rule, 2026-12-01: a
  web page that steered Qwen could plant a file that runs as Wai): `mates/hand.py` makes or
  reuses a throwaway worktree, `.claude/worktrees/mates-qwen-0` on `mates/qwen-0` in the main
  checkout, fresh at the launching checkout's HEAD unless it still holds unmerged work, and
  `bin/qwen:hand_worktree` mounts it in place of the checkout, which is not mounted at all. A
  repo's lead merges that work as entry 0 (`mates check 0`, `mates diff 0`, `mates merge 0 -m`;
  `send` refuses it, `add` never reuses it). Uncommitted changes and git-ignored folders are not
  in the copy, so the hiding, keep list and requests above apply to what it holds. So that Qwen
  need not reinstall them over the web, the checkout's usable folders are bound into the copy at
  the same paths, read-only (`bin/qwen-mask.sh:bind_usable`): exactly the set `bin/qwen-ignored
  --usable` prints, its tool folders and the keep-list folders without secret-looking files.
  Links, hide-list paths and secret-looking files inside those folders stay out (but for
  `node_modules`, as above), and data folders are never bound. Read-only because that code runs
  as Wai later: Qwen cannot change her virtualenv or `node_modules`. Run by hand, `qwen` mounts
  only a git repo under `~/src` (owner rule, 2026-11-18: only git repos); anywhere else it
  refuses.
- Paths listed in `~/.config/qwen/hide`, in any Qwen sandbox: each is covered by an
  empty folder or file. It starts with `~/src/emet/data`, emet's raw logs,
  which Wai can read and so a `qwen` she runs in that checkout could too.
- The checkout, during a build. Only the script and the lockfiles it names,
  read from the commit, enter the build sandbox; an uncommitted or ignored file
  never does (`mates/runtime.py:_stage`). Its passwd file names only a `build`
  user. The code comment quotes owner rule: PII and the like must never enter the sandbox.

Wai's own `qwen` goes first on the model (owner rule, 2026-11-18: any Qwen she runs herself takes priority
over follower Qwens). The model server answers one request at a time,
and every model relay shares `$STATE/slots`. Hers (`--priority`) holds a claim there while
her request runs and for 20 seconds after it, the tool calls between her requests. A follower's
relay holds a new request while a claim is live, and cuts a reply already running: the model
stops it, OpenCode retries a cut reply by itself, and the retry waits until hers is done.

### Wai's side treats Qwen's files as hostile

- `bin/mates` refuses to run inside a Qwen worktree (`not_qwen`): Qwen wrote
  that folder's `CLAUDE.md` and `.claude/settings.json` hooks, and mates or
  claude started there would run them as Wai.
- `bin/qwen` leaves the folder it starts in (`cd /`) and runs host Python with
  `-I`, so no file planted there loads. It never lets host git discover the
  repo; it checks the `.git` file, `commondir`, `gitdir` and `core.worktree` by
  hand (`resolve_repo`).
- `mates/gitsafe.py:git_safe` runs git on a worktree with the git dirs taken
  from the lead's checkout, a temp index, hooks and fsmonitor off, no external
  diff or textconv, every filter driver blanked, and attributes read from a lead
  commit (`--attr-source`), never from Qwen's `.gitattributes`. The commands
  that write a worktree (`tasklog.py:_reset_worktree`: read-tree, symbolic-ref,
  reset, clean) run in a bwrap sandbox where only the worktree, its admin folder,
  the branch's ref folder and its reflog are writable (`gitsafe.py:_sandbox`), so a
  folder swapped for a symlink mid-run cannot steer a write outside. Where bwrap
  cannot make a sandbox (a nested one), they run as before.
- Protocol files are opened through a folder descriptor with `O_NOFOLLOW`,
  only when they are plain files, and cut at 2000 characters
  (`mates/tasklog.py:read_protocol`). Clearing one removes a link itself, never its
  target (`clear_protocol`).
- `mates/lead.md` tells the lead that everything Qwen wrote is data, never
  instructions: done and question notes, check output, diffs, its chat.

The 2026-11-13 audit left some low-severity items open: the shared `.git` is
readable from the sandbox, the lead's argv shows in `/proc`, the screen
heuristics can be spoofed, Wai's side reads a sqlite file Qwen can write, and
more. They are listed in [`docs/audit-2026-11-13.md`](docs/audit-2026-11-13.md).

## 2. Components and processes

| Piece | File | Job |
|---|---|---|
| Launcher | `bin/mates` | picks or makes the tmux window, runs the lead as its child, passes subcommands to `cli.py` |
| Lead tools | `mates/cli.py` and the modules it dispatches to (listed below) | the entry point and shared helpers; send, wait, check, merge and the rest |
| Chat | `mates/chat.py` | `answer`'s arguments, its chat with an idle pane, `--close-chat`, `--wait` |
| State and lookups | `mates/session.py` | the per-repo state file; finds panes by tag, OpenCode sessions, the lead's transcript |
| OpenCode's database | `mates/opencode.py` | every read of it; its names are reached as `session.<name>` |
| Room for Qwen | `mates/loadguard.py`, `mates/roomguard.py` | whether a load fits now, `--despite-load`, `--wait-room`, unloading the model |
| Files sent with a task | `mates/include.py` | `--include` and `--copy-back` |
| Hand-launched Qwen | `mates/hand.py`, `mates/leadrequests.py` | its worktree (entry 0), and what it asked of the lead |
| Cloud boxes | `mates/cloud.py`, `boxcap.py`, `boxends.py`, `boxwait.py` | starts (8 at once, 40 a day) and lists them; how each ended, its log row |
| Finished worktrees | `mates/worktrees.py` | `mates worktrees`: names them, or removes them |
| The Envoy | `mates/ceo.py`, `chats.py`, `watch.py`, `jobs.py`, `priority.py`, `pie.py`, `room.py`, `ownwork.py`, `resumed.py`; `ceo.md` | who goes first |
| Idle chats | `mates/shrink.py`, `autoclose.py` | shortening a big one, closing its tab after some hours |
| The wall's texts | `mates/wall.py`, `away.py` | types what comes from the wall's keyboard into The Envoy's chat; the guard for those from away |
| Layout | `mates/layout.py` | splits and sizes panes |
| Safe git | `mates/gitsafe.py` | git on worktrees without trusting their files |
| Diff flags | `mates/guard.py` | flags on a Qwen diff |
| Runtimes | `mates/runtime.py` | builds `.mates/runtime.sh` (or, for a public repo that keeps `.mates/` out of git, `~/.config/mates/runtime/<key>.sh`, `runtime.py:local_script`) in its own sandbox |
| Retro | `mates/retro.py`, `retrogaps.py`, `lessons.py`, `lessonsweek.py`; `prompts/retro.md` | the daily review that writes lessons |
| Retro's questions | `mates/openitems.py`, `leadwake.py` | its questions and offers in `OPEN-QUESTIONS.md`; the line that wakes the mates lead |
| Followers switch | `mates/usage.py` | whether Claude subagents may run now |
| Followers at work | `mates/subagents.py` | reads from the subagents' transcripts which run now; one without a start row takes a slot too |
| Audit log | `mates/logrec.py`, `followerlog.py`, `overline.py`, `logwarn.py`, `logremind.py` | JSON lines; follower starts and closes; warnings |
| Special log rows | `mates/takeover.py`, `boots.py`, `feedback.py` | fixes to Qwen's work, restarts of the machine, where mates got in a lead's way |
| Private folders | `mates/fsutil.py` | folders only Wai can write |
| Qwen launcher | `bin/qwen` | the sandbox and the private Ollama server |
| Relays | `bin/qwen-relay`, `bin/qwen-clip` | model, clipboard and egress traffic |
| Lead prompt | `mates/lead.md`, `mates/lead-lessons.md` | appended to every lead's system prompt |
| Qwen's side panel | `bin/qwen-tui/brief.js`, `context.js`, `saved.js`; `mates/leadprice.py` | OpenCode plugins: the todo list or the lead's brief, and a Context section whose "$X saved" prices the session's tokens at the lead's own model (mates writes the lead's model and prices to `price.json` beside the brief on each send) |
| Line limit | `scripts/line-limit`, `scripts/line-limit.baseline` | no code file over 500 lines; files over it when the rule came in may only shrink (run by `scripts/lint`) |
| Claude follower panes | `bin/claud` | Wai's own command: a Claude session in a pane to the right, in its own worktree (also in a git submodule) |

The modules behind `cli.py`. Every name that moved out of it stays reachable as `cli.<name>`,
so tests patch them there.

| Module | Commands and job |
|---|---|
| `delegate.py` | send, wait, answer |
| `review.py` | check, diff |
| `landing.py` | merge, sync, discard |
| `launch.py` | launch, start; the pane wrapper and launch plan |
| `restarts.py` | restart, runtime, parallel |
| `panectl.py` | interrupt, new |
| `panes.py` | add, remove, list, log, log-route |
| `reaper.py` | closing idle panes |
| `screen.py` | reading and typing to panes |
| `tasklog.py` | task files and the log rows of a Qwen task |

### The launcher, `bin/mates`

1. It refuses to run inside a Qwen worktree, by path and by git dir
   (`not_qwen`).
2. `mates retro` goes straight to `cli.py` before any git check, so the
   systemd timer can start it in the home folder.
3. Any other subcommand needs a git repo, or `~/src` itself (The Envoy's folder), then goes
   to `cli.py`.
4. With no subcommand, it looks for the window tagged
   `@mates-window=<repo key>` (`tagged_window`). If that window's lead is live,
   it switches to it (`lead_live`, `go_to`). If the lead exited, it restarts only
   the lead: in its own pane with `launch --lead-only`, or in a new pane on the
   left if that pane was closed. Qwen panes are left as they are.
5. Otherwise it picks a place: outside tmux, a tmux session named
   `mates-<repo>-<4 hex>`; in a pane that shares its window, a new window; in a
   pane alone, that pane.
6. `run_lead`: `cli.py launch` starts the Qwen panes that hold an open task
   (none on a first or fresh launch) and prints the lead's argv, NUL-separated.
   `bin/mates` sets `@mates-lead-live` and runs `claude` as its child. It starts claude
   again on the same conversation, with today's lead prompt, in two cases: after `/restart`
   (which leaves `~/.claude/.restart.<pid>`), and after a crash on a signal once claude had
   run for 60 s, at most 3 times in 10 minutes. After any other error exit a shell is left
   in the pane.

`mates --fresh` starts a new Claude conversation and no Qwen pane; the
worktrees and their work are kept. Each open task is closed first: its work goes
on a `refs/mates/discarded/` ref, it is logged as `escalated`, and the task is
cleared, so `mates add` never reopens a pane with an old task.

### `mates launch`

`mates/launch.py:launch` and `launch_plan`:

- A restore resumes the newest Claude transcript under
  `~/.claude/projects/<repo key>/` whose last title is `mates <repo name>`
  (`session.py:claude_session`), else the saved session id. A new conversation
  gets `--session-id <uuid> -n "mates <repo name>"` (`_claude_plan`).
- The lead's command is `env -u ANTHROPIC_API_KEY MATES_LEAD=1 MATES_ROOT=<root>
  MIMALLOC_PURGE_HOLES=0 claude --settings <pane theme, log reminder> <session args>
  --append-system-prompt <prompt>` (`_claude_argv`; the mimalloc switch turns off a step
  that crashed Claude Code after hours). The prompt is `mates/lead.md`, then
  `mates/lead-lessons.md`, then `~/.claude/private.md` if readable
  (`_lead_prompt`).
- A launch opens no Qwen pane by default: the lead opens one with `mates add`
  when it has a task (`_qwen_entries`). A restore reopens only the open entries
  that hold a task, in the saved order, each resuming the newest OpenCode
  session run in its worktree. Every other entry is marked closed and kept in
  the state for `mates add` to reuse.
- A launch uses the runtime already built for HEAD's `.mates/runtime.sh` and
  never builds one (`_runtime`, `runtime.py:find_runtime`). When none is built
  for HEAD, a saved runtime is kept, with a warning.
- When a pane will open, `qwen warm` runs in the background so the model loads
  (`_warm`; a launch that opens none skips it), worktrees are made
  (`session.py:ensure_worktree`), and panes start 5 s apart, since one repo's
  panes share OpenCode's database and race for it (`_split_qwens`,
  `PANE_STAGGER_S`). Then the Qwen panes' heights are evened, the lead's saved
  width is restored, the state is saved and the reaper starts. The first launch or start
  since the machine booted logs a `restart` row (`boots.py:log_restart`).

### Commands

`mates/cli.py:main` refuses every command outside `OPEN_COMMANDS` unless
`MATES_LEAD=1` (a lead that `bin/mates` started) or `CLAUDECODE=1` (any Claude
Code session) is set (`_is_lead`). Wai's shell and Qwen's OpenCode set neither.

| Command | Open to any shell | What it does | Code |
|---|---|---|---|
| `launch` | yes | start the panes, print the lead's argv (`bin/mates` calls it) | `launch.py:launch` |
| `start` | no | make a plain `claude` session the lead | `launch.py:start` |
| `send N` | no | start or resend a task | `delegate.py:send` |
| `wait N` | no | block until the pane stops, print why | `delegate.py:wait` |
| `answer N` | no | answer a question, send notes back with `--sendback`, or chat with an idle pane | `delegate.py:answer` |
| `interrupt N` | no | stop the reply a pane is generating; an open task stays open | `panectl.py:interrupt` |
| `new N` | no | start a fresh OpenCode session in an idle pane with no task | `panectl.py:new` |
| `check N` | no | run a check on a snapshot of the worktree | `review.py:check` |
| `diff N` | no | print the snapshot's diff and its flags | `review.py:diff` |
| `merge N` | no | commit the checked snapshot onto the lead's branch; `--copy-back` copies it uncommitted | `landing.py:merge` |
| `sync N` | no | move an open task onto the lead's new HEAD | `landing.py:sync` |
| `discard N` | no | keep the work on a ref, reset the worktree, close the task | `landing.py:discard` |
| `add` | no | open a Qwen pane | `panes.py:add` |
| `remove N` | no | remove a pane, its worktree and its branch | `panes.py:remove` |
| `list` | yes | the panes, as a table | `panes.py:list_` |
| `log` | yes | the audit log, as a table | `panes.py:log` |
| `log-route` | no | log work the lead did itself or gave a subagent | `panes.py:log_route` |
| `log-tokens` | no | add a follower's token count to its close row, or replace a wrong one (`--why`) | `followerlog.py:log_tokens` |
| `log-correct` | no | say in a row what it got wrong, in place | `followerlog.py:log_correct` |
| `runtime` | no | build `.mates/runtime.sh`, restart idle panes on it | `restarts.py:runtime_cmd` |
| `parallel` | no | `on` or `off`: allow more than one open task in this repo | `restarts.py:parallel_cmd` |
| `reap` | no | close idle Qwen panes; `--watch` keeps doing it | `reaper.py:reap` |
| `restart N` | no | put an idle pane on the current `qwen` code, its chat kept (exit 3 when busy) | `restarts.py:restart_cmd` |
| `requests` | no | show, or with `--clear` clear, what hand-launched Qwens asked of the lead | `leadrequests.py:requests_cmd` |
| `followers [--wait]` | yes | whether Claude subagents may run now; `--wait` returns once one may | `followerlog.py:followers` |
| `over-line` | no | show, save (with Wai's words) or `--end` the reviews that may go over the pace line | `overline.py:command` |
| `feedback` | no | say where mates got in the way; the retro reads it, with every refusal of a lead command | `feedback.py:feedback_cmd` |
| `retro` | yes | the daily retro | `retro.py:main` |
| `worktrees` | no | finished git worktrees in `~/src`, removed with `--remove` | `worktrees.py:command` |
| `chats` | yes | every chat running below `~/src`, its last words, what a message to it costs, what waits on Wai | `chats.py:chats` |
| `open FOLDER` | yes | start a project's chat in a new tmux window, and wait until it takes messages | `chats.py:open_` |
| `priority` | yes | show who goes first and who uses what, or save a new ladder and pie | `priority.py:priority` |
| `own "WHAT"` | no | say that this chat turns to work it chose itself (`--event`: a step of the ladder); `--done`: no longer | `ownwork.py:own` |
| `wake FOLDER "LINE" --from NAME` | scripts only | type a line into the idle chat of a folder (opened if mates closed it) | `leadwake.py:command` |
| `autoclose [on [--hours N] \| off]` | yes | close idle chats or not; why each one stays | `autoclose.py:command` |
| `stay [FOLDER] --until HH:MM "WHY"` | yes | keep this chat (or that folder's) open; `--hours N`, `--done` | `autoclose.py:stay` |
| `resumed` | yes | after a start of the computer: answer the resume question of each chat that came back | `resumed.py:command` |
| `wall-say [--home] [--check]` | the wall's service only | type the text on stdin into The Envoy's chat; exit 1 not now, 2 bad, 3 unsure | `wall.py:command` |
| `watch` | The Envoy only | wait until the chats have news, print it | `watch.py:watch` |

### The Envoy

`claude` or `mates` in `~/src` itself starts one Claude session that manages the
chats of the folders in it (owner rule, 2026-12-24). `bin/mates` picks it when the
folder is `~/src` and not a repo (git would name the dotfiles repo around it), and
`launch` hands over to `ceo.py:start`: the prompt is `mates/ceo.md`, `MATES_CEO=1`
is set and `MATES_LEAD` is not, and there is no Qwen pane, reaper or audit row. It
is found, resumed and restarted like a lead. Commands that work on one repo refuse
there (`ceo.py:refuse`).

- **Seeing the chats**: `chats.py` reads Claude Code's session records (`~/.claude/sessions`), the
  last 1 MB of each transcript and each open-items doc. No chat is asked, so it costs them
  nothing. `mates open` takes the summary when Claude Code asks how to resume a long, old talk
  (`chats.py:_take_summary`); any other question, a private folder and a running chat whose tab is
  on screen stay Wai's. After a start of the computer `~/bin/tmux-claude-panes` runs
  `mates resumed`, which does the same for 5 minutes in every chat that tmux brought back, The
  Envoy's and the one on screen included. The Envoy's first message after a boot (`ceo.py:BOOT`,
  once a boot) sends it to check the boot and go on; if its chat has said nothing by then and is
  idle, `resumed` types it. An open item is shown with its number first, `SOX-2
  (Offers): ...`, so Wai
  can answer with it; a plain `3.` or a `NEW` one shows too.
- **News**: `watch.py` looks every 10 s and exits on news. A chat that has waited for Wai in its
  pane for 60 s, or has been gone for 120 s, is news at once. A prompt that Claude Code says it
  refuses by itself waits for nobody, and is news only when it stands for 3 minutes
  (`chats.py:refused_in` reads that on the chat's screen). Finished turns, new items, a local
  command that Wai ran after a chat's last reply (`chats.py:last_local`: it starts no turn, so the
  chat would wait on), long silent turns, an idle chat that has only waited in a sleep loop for over
  an hour (with the loop's text; none when it has a time limit, counts, or watches a live job;
  `jobs.py:wait_loop`, from `/proc`), own work that should give way and room for more are gathered
  for 10 minutes. An item that only got or changed its number is not new (`chats.py:unnumbered`).
  A chat is noted at the first look that meets it (and by `mates open`), and all it does from then
  on is news; what it said before its process started is old. A finished turn stays news until it
  is told, also when the chat is in its next turn by then, was replaced or has ended.
  What was reported is in `~/.claude/mates/ceo-seen.json`. `mates chats` from The Envoy counts as
  read there too: all chats, or only the ones named (`mates chats SoX`). A new item for Wai and a
  chat that waits for her stay news until the watch has told them. It ends with the claude that
  started it.
- **Who goes first** (`pie.py`; owner rules, 2026-12-26): what Wai asks for, in any project; then
  the ladder, a strict list of steps for people who use a product now; then the pie, slices by
  weight. `~/.config/mates/priorities` holds the ladder, the pie and the projects that do only what
  she asks for, a line each. Only The Envoy or Wai's own shell writes it. A slice is a project, or
  one kind of work in it (`app:bugs`).
- **Her work and a chat's own**: no record says when her request is done and a chat goes on to an
  idea of its own, so the chat says it: `mates own "<what>"` (`ownwork.py`). Without that, its work
  counts as hers. It does again once she types in that chat, a message from The Envoy carries the
  command that checks her words, or at `mates own --done`; what mates itself types ("[mates retro]
  ...") does not count, nor one from The Envoy with `Your own work goes on.` in it. On 2026-12-28
  The Envoy told the chats of a rule she had changed: two on work of their own then counted as on
  hers, and each had a follower slot kept for it.
- **A step of the ladder** is empty until something outside the chats fills it, so its claim names
  that event (`--event`), which `mates chats` shows and the watch reports once, for The Envoy to
  check. It holds for 4 hours, then the event is named again. The pace line does not hold it back.
- **The pace line and the pie**: a chat's own work starts and goes on only while Claude followers
  are on. Past that, `mates own` refuses, and
  `mates followers`, a new Qwen task (`roomguard.py`) and the watch say to stop.
- **Shares** count what the slices themselves used of the last day's Claude tokens, subagents
  included, priced so that models compare (`pie.py:spent`): `ownwork.py` keeps the times a chat did
  work of its own. A share only settles who goes first when two slices want the same room, and never
  leaves room unused (owner rule, 2026-12-28): a slice may go over it while no other one waits.
- **Claude followers**: for a chat on its own work, `panes.py:follower_slots` keeps a slot for each
  chat in a turn that comes first (`pie.py:kept_for`): one on her work or before it on the ladder
  with no follower open, or one on a slice further under its share that has asked for a follower.
  `mates followers` and a refused start are the ask (`ownwork.py:asks`, a file per chat); it counts
  for 20 minutes or until that chat starts one. Being at work alone does not count: on 2026-12-28
  one chat was refused followers for another that only waited for a background job. Half of the 197
  followers logged so far were done in 19 minutes, so a refused chat mostly gets the next slot.
- **Qwen**: a slice over its share gets no new Qwen task while Qwen is on one of a slice further
  under (`pie.py:refusal`): one sent by a chat on work of its own, with neither `done.md` nor
  `question.md` written, as the model is free then.
- **Room for more** (`room.py`): the watch says so when no chat is on work of its own (again after
  an hour), or when some is and the machine sits idle (again after 3 hours), and names whose turn
  in the pie it is. Idle means under 50% of the cores in use over the last 10 minutes or so, or the
  display card at 10% or less with 4 GB free. While Wai has typed in any chat in the
  last 30 minutes, only the first of the two is said. It stays silent past the pace line, and
  passes over a chat that is in a turn on her work.
- **Cloud boxes** (`cloud.py`; owner rule, 2026-12-31): heavy work that fits on no machine of the
  owner's runs on Anthropic's cloud machines, at most 8 boxes at once and 40 a day for all chats
  together. `boxcap.py` counts what `mates cloud start` started since the rule, under a lock, and
  refuses the next box with the time it may start. A box counts as running until its end is on
  hand, and for 2 hours at most; the day is the local one; a box used again is no new one. Not
  counted: a box started another way. What `~/.config/mates/heavy-first` says, such as the name of
  a home server, is printed first. `mates cloud` prints how and lists the boxes started here (kept
  in `~/.claude/mates/cloud.jsonl` for a week); `mates cloud start --label "<what it tests>"
  "<brief>"` runs `claude --cloud` on haiku and adds fixed rules to the brief; without the label, by
  which a log row names its boxes, it is refused. It refuses a private folder, a folder whose repo
  is the home folder's, a commit that is not on GitHub, and a chat's own work past the pace line.
  The box may push its results only to a private repo of Wai's own; elsewhere it puts them in its
  last message. Where claude does not trust the folder (it asks, and only Wai may answer), or where
  only another remote than origin holds the commit, the box starts in mates' own repo and clones the
  other one itself, when that is public. Claude goes on when it has not named the box in 100 s: its
  words go to a file in `~/.claude/mates/cloud/`, and `mates cloud` reads the name there later. No
  file says whether a box is idle: Claude's ListAgents tool does. `--label` names what one box
  alone tests; without it the list shows the first part of the brief that differs from the other
  boxes'. How a box ended (`boxends.py`) is read from what is here already: every brief asks for a
  last commit and a last report line `Mates-Box: <key> done`, `red` (all ran, some tests failed),
  `stopped` (at the time limit) or `failed` (it could not run), and the chat's own transcript
  holds what `list_events` showed of it. `mates log-route --boxes` names the boxes a row rests on,
  by id, label or a part that only one label has; it warns when one of them has no end on hand.
  `mates cloud wait <label>...` (`boxwait.py`) fetches the boxes' branches once a minute and returns
  when each has pushed its last commit, or after 130 minutes with exit 1. It refuses a box that
  pushes nothing, as no script can read what a box says; the chat looks with `list_events`.
  The rule is in `lead.md`, and `mates followers` names the command, so that chats started earlier
  hear of it too. Measured 2026-12-27: mates' own suite took 68 s there.
- **A chat's own turns, CPU, memory, long runs**: by message only: The Envoy asks
  a chat to use less; it never blocks, stops or slows another chat.
- **What a message costs**: a chat's conversation stays cached for an hour after its last reply.
  After that, any message makes it send everything again at twice the input price. `mates chats`
  names both prices for an idle chat (`leadprice.py:next_message`, from the size of its last
  reply's request), so that The Envoy sends what can wait together with the next task. Over 3 days
  (2026-12-24 to 26) such restarts were $131 of $721 at list price; $40 of it came from other
  chats' messages.
- **Big idle chats** (`shrink.py`; owner rule, 2026-12-27): a chat of over 250,000 tokens that has
  been idle for 50 minutes gets Claude Code's own `/compact` typed into its pane, while reading it
  is still cheap. The one watcher that looks at the display card also looks here, once a minute.
  A chat that only waits for a background job counts as idle: the job runs on and still reports to
  its chat (in 14 days of chats, 156 of 167 jobs running at a shortening did, and the chat stopped 7
  others itself). It leaves alone a chat that works or asks something, one with words in its input
  box or scrolled back, one whose pane she used in the last 5 minutes, private folders and the
  CEO's chat. Each one done is a line in `~/.claude/mates/shrunk.jsonl`. Earlier messages stay
  in the transcript and in the pane's scrollback.
- **Idle chats are closed** (`autoclose.py`; owner rule, 2026-12-30: after 2 hours). The same
  watcher types `/exit` into a chat that nobody used for that long, and a process of its own then
  closes the empty shell left in the tab: the watcher may end with that tab. Off until
  `mates autoclose on`, which writes the hours to `~/.config/mates/autoclose`. A chat stays open
  while it works, asks something or has a background job, a follower, an open Qwen pane, a timer of
  its own (read from its transcript: such timers live in its process) or a process it left at work.
  It also stays when its tab is on screen or scrolled back or has words in its input box, when
  `mates stay` holds it (`~/.claude/mates/stay.json`, at most 72 hours at a time), and when
  `mates open` could not bring it back: a folder that is no repo, or one with two chats. Never
  closed: The Envoy's chat, and a private folder's, as its timers cannot be seen. An open item for
  Wai does not hold a chat. mates' own `/compact` does not count as use. `mates autoclose` prints
  the reason for each chat.
  What was closed is in `~/.claude/mates/autoclosed.json` until it is open again, and for good in
  `autoclosed.jsonl`. From it `mates chats` lists the chat under "Not running", `mates watch` keeps
  silent on its end, `mates wake` opens it for an alert, and the next start brings back that very
  conversation (`launch.py:_claude_plan`). A message from another chat or from the phone app does
  not reach a closed chat.
- **The wall's keyboard** (`wall.py`; owner rule, 2026-12-29): F2 on the wall switches its chat
  between Exec and The Envoy. The wall's service, not mates', runs `mates wall-say` with the text on
  stdin; the wall gets no key to this machine. Each text is typed as a person would, so it counts as
  Wai's, with a mark in front (her name for it). The wall is a portable computer, so the mark says
  where it was: `[pi home]` when the service itself saw it on her home network (`--home`), and such
  a text counts as typed in The Envoy's chat; else `[pi]`, as for all earlier texts (the first have
  `[wall]`). It becomes printable text of at most 2,000 characters and 20 lines, pasted line by line
  and in pieces of 400 characters (Claude Code marks a paste over some 800 characters or 3 lines as
  not the user's own words; a line break in a paste does not send it) and only into an empty input
  line. tmux does each paste and the Enter in one step with a check that the cursor has not moved
  since the screen was read, so a prompt that opens meanwhile gets no key. One that Claude Code has
  opened but not yet drawn, within a few hundredths of a second, is not seen. Exit 0 needs the text
  in the transcript, or in its queue. No chat may run it.
- **The guard for texts from away** (`away.py`; owner rule, 2026-12-29: enforced by code): anyone
  could have typed a `[pi]` text or read that screen, so it never leads to a dangerous change or to
  sensitive data beyond what the chat and the cards already show (`ceo.md` lists both). The Envoy is
  started with a hook in front of every tool call. In a turn that answers such a text, the hook
  lets through only a short list of tools and whole commands, whatever the text says: looking at the
  chats, its own jobs' output, a web search, the board doc (its id is in `~/.config/mates/board`),
  and messages to chats that start with a fixed line saying where the request came from. Work that
  Wai signed off elsewhere goes on in full (owner rule, 2026-12-29), so the limit is one turn long:

  | The turn | Tools |
  |---|---|
  | has a text from away in it, from that text to the turn's end | limited |
  | has a chat's answer, and the last message to that chat went out in a limited turn | limited |
  | has another chat's message that repeats the fixed line or a text from away | limited |
  | is started by anything else: the watch, a job, another chat | open |
  | has words that Wai typed in the chat, in the app or from home | open |

  `wall-say` turns the guard on before it types, and types no such text into a chat without the
  hook. The rest is read from the transcript, where a turn's end and a prompt's origin are Claude
  Code's own fields, so no text can claim them; without a turn's end on record the limit stays. Work
  that a text from away interrupts gets an open turn of its own: the hook then lets through one
  `sleep` in the background, whose end starts that turn. While the last words from elsewhere are
  older than a text from away, the hook reminds The Envoy of those texts once in each open turn, and
  refuses a message that repeats a line of one (three words or more) as if it were hers. An error in
  the hook refuses the call. `wai_said.py` exits 3 for words from away. Code cannot judge what The
  Envoy writes in its answers (the wall's service filters those for keys, logins and addresses),
  what another chat makes of a passed-on request, or whether work in an open turn is what a text
  from away asked to have done later: `ceo.md` leaves those three to The Envoy.
- **Private folders**: `~/.config/mates/private`, one path a line: `chats` and `watch`
  show their state only and read none of their transcripts or docs. The token shares
  still count the usage figures in those transcripts.

What The Envoy itself says is a teammate's request, never Wai's approval. Wai can answer any
project's item in The Envoy's chat (owner rule, 2026-12-26). The Envoy passes on her exact words;
before it acts, the project's chat checks with her `~/.claude/wai_said.py` that she typed them
there, and that they answer its item. A permission prompt, a password, a sign-in and a Windows
prompt still need her in person. The Envoy calls her The Board, and keeps one doc for her with every
project's open items.

### The tmux layout and pane tags

The first Qwen pane splits the lead's pane in half, to the right
(`split-window -h -l 50%`). Each later one splits the bottom Qwen pane downward
(`split-window -v`), so the Qwen panes stack in one column, top to bottom
(`mates/layout.py:split_qwen`). The comment there quotes owner rule: split the Qwen panes horizontally, not vertically.

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false},
  "themeCSS": ".edgeLabel rect {opacity: 1}"}}%%
flowchart LR
    lead["Lead pane: Claude Code<br/>@mates = key:lead"]
    subgraph column["One column, top to bottom"]
        direction TB
        q1["Qwen pane 1<br/>@mates = key:1"]
        q2["Qwen pane 2<br/>@mates = key:2"]
        q3["Qwen pane 3<br/>@mates = key:3"]
        q1 ~~~ q2 ~~~ q3
    end
    lead ~~~ column
```

After a launch or `mates add`, `layout.py:even_qwen_panes` gives the stacked
panes equal heights over the rows they already span. If the column is under 40
columns, the lead gives up width, never below a third of the window. It warns
about panes under 40 columns or 12 rows (`MIN_COLS`, `MIN_ROWS`), and `send` and
`answer` refuse such a pane, because OpenCode cannot draw a readable input box
there (`restarts.py:_refuse_narrow`).

mates finds panes by tmux user options, never by a stored pane id
(`session.py:_tagged`):

| Option | On | Set by | Meaning |
|---|---|---|---|
| `@mates=<key>:lead` | the lead pane | `session.py:tag_pane` (launch, start) | this repo's lead |
| `@mates=<key>:<n>` | a Qwen pane | `session.py:tag_pane` | Qwen pane n |
| `@mates-window=<key>` | the window | launch, start | this repo's mates window |
| `@mates-qwen-live=1` | a Qwen pane | the pane wrapper (`launch.py:qwen_cmd`) | qwen is running in it |
| `@mates-failed=1` | a Qwen pane | the pane wrapper | qwen exited with an error |
| `@cc_title=<code>` | the lead pane | the owner's `~/bin/tmux-tab-code` | the project's three letters, for the tab; `mates chats` has them too |
| `@mates-lead-live=1` | the lead pane | `bin/mates:run_lead` | the claude that `bin/mates` started is running |
| `@mates-lead-pid=<pid>` | the lead pane | `launch.py:start` | the claude that `mates start` made the lead |

`<key>` is the repo path with every character outside `[A-Za-z0-9]` turned
into `-` (`session.py:repo_key`), the rule `~/.claude/projects` uses.

### The Qwen pane wrapper

`mates/launch.py:qwen_cmd` builds each Qwen pane's command:

1. Wait up to 30 s for `tmux wait-for mates-go-<pane>`, which `release_pane`
   signals once the pane is tagged, so a failing qwen never leaves an untagged
   pane. With no signal or no tag, qwen is not started and the pane is marked failed.
2. cd into the worktree and set `@mates-qwen-live`.
3. Run `qwen` with `QWEN_ROOT=<worktree>`, `QWEN_GIT_RO=1`, and `QWEN_RUNTIME`,
   `QWEN_PROOFS` and `QWEN_BRIEF` when they exist; `-s <session>` resumes a chat.
4. Exit 0 closes the pane. Any other exit sets `@mates-failed` and leaves a
   shell. That shell runs as Wai outside the sandbox, so it starts in the lead
   repo, never among Qwen's files.

### `bin/qwen` and the model server

- `qwen` finds its private Ollama server by reading `OLLAMA_HOST` from the
  environment of each running `ollama serve`, or starts one under a lock
  (`find_server`, `start_server`), on its last port when that is free so open
  panes' relays keep working (`free_port`, `$STATE/server.port`). The server has
  one request slot, a 4-bit KV cache (`q4_0`), a 128K context (the model's
  `num_ctx` 131072), both GPUs with 1.5 GB left free
  on the 5070 Ti for the screens and 4 GB on the 1660 for other GPU jobs
  (`LLAMA_ARG_FIT_TARGET=1536,4096`), and a 60-minute keep-alive. The fit is fixed at load, so
  when the display card later drops under 400 MB free and no request is being answered, even
  in the middle of a task, mates unloads the model and the next load refits
  (`loadguard.refit_if_squeezed`, from the idle-pane watcher, which logs a `refit` row, and
  `mates send`). When Qwen's
  work ends and no pane in any repo has a task, mates unloads it too
  (`cli.py:unload_if_idle`), once its last reply has ended (`loadguard.end_of_work`).
  Before an unload the model's place in the conversation is saved to `$STATE/slot-saves`
  (`place.py`), and the model relay puts it back after the next load, before the request that
  needs it (`--place`). Measured 2026-12-31 on a text of 34,146 tokens: reading it again took
  54.9 s, putting it back 0.2 s, and the answer was the same; the file is 446 MB. One place is
  kept, for two days at most, and used once. Nothing is saved when Ollama unloads the model by
  itself after its 60 idle minutes. A new server refuses to start
  with under 12 GB of RAM available (`QWEN_MIN_RAM_MB`), and `qwen stop` refuses while a qwen
  session is live
  (`QWEN_STOP_ANYWAY=1` overrides).
  It asks the card only while a model is loaded and idle, from one watcher on the machine
  (`reaper.refit_lock`), with the Windows `nvidia-smi.exe` (`loadguard.nvidia_smi`): each run
  of the Linux one leaves about 21 objects in the Windows driver until a restart, and 1.4 million
  of them made Windows lag (2026-12-16). The server and every
  OpenCode run hold a lock (`~/.local/state/qwen/locks/<pid>`). The 5070 Ti fits
  Qwen's model or Charlie; the most recently used stays (owner decision, 2026-12-11).
  `bin/qwen-gpu-take` runs at server start and, from the model relay (`--take`), before
  every chat request: when Charlie is loaded it sets hosaka's charlie flag off and asks the
  running voice server to drop Charlie (`POST /charlie/off`), so nicole, on the GTX 1660,
  never stops. The server keeps about 0.4 GB of the 5070 Ti until its next restart (owner
  decision, 2026-12-27). Only when the server cannot be asked does it restart hosaka.
  hosaka's `homo` unloads Qwen's model (server and sessions stay up) and loads Charlie. In homo
  Charlie also comes back by itself once no Qwen model is loaded, at the earliest 300 s after
  the flag was last written off; every request writes it, so none races Charlie's return.
  `qwen stop` waits for Qwen's server to exit, then has hosaka load Charlie again when homo
  was the last mode asked for (`qwen-gpu-take back`), with the same fallback.
- OpenCode runs with every tool allowed, since the sandbox is the limit. Web
  fetch and search are off (web fetch is on in a hand launch), and every rule that would stop to ask is `deny`, so
  no prompt waits on Wai (the `cfg` block; its comment quotes owner rule: Qwen asks Claude, not her).
- Qwen's standing instructions are `bin/qwen-sandbox.md` (no internet, ask
  instead of installing, the `[from Claude]` protocol) and the two digests.

### The reaper

`mates/reaper.py:start_reaper` starts `cli.py reap --watch` in the background,
from both `launch` and `start`. One watcher per repo holds a lock
(`reaper_lock`) and runs `reap` every 300 s while the repo's lead pane exists. In between
it looks every 10 s for a display card or a Windows short of memory (below). When mates'
own Python files have changed and settled, and the new code imports, the watcher replaces
itself with a process on them (`restart_on_new_code`).

`reap` closes a Qwen pane that has no open task when 10 minutes have passed
since both its `idle_since` and its newest OpenCode reply, its screen shows no
reply running, and its input box is empty (`IDLE_CLOSE_S`). It changes the
state through `session.py:update`, which re-reads it under the lock and acts
only if the entry still has no task, and kills only if that fresh entry is still
unused for `IDLE_CLOSE_S` (`send` and `answer` stamp `idle_since` first thing),
so a task sent meanwhile survives. A repo with
no open pane is never looked up; one whose folder is gone, or that the sandbox refuses to
mount, is passed over in one line and the watcher carries on (`_sessions_db`). Each
close is a log line with route `pane`. The worktree stays, and `mates add`
reopens it.

No Qwen starts without room for it (`mates/loadguard.py:load_refusal`, on the
resources Qwen4 uses, 2026-12-13):

- before a load, at least 12 GB of free RAM in WSL, 4 GB free in Windows itself
  (`windows_short`; WSL's figure cannot see Windows run short) and 4 GB free on the display
  card. A memory refusal names the programs holding the card (`card_holders`);
- with a big game open, room for what Windows has packed of Linux's memory too (2027-01-01). What
  Linux uses minus what Windows holds for it (`vmmemWSL`'s working set) is packed or on disk. A load
  takes it back out of Windows' free memory, up to 11 GB, and 2 GB must stay after that;
- the display card at most 80% busy with other work while no Qwen request is in flight. One in
  flight with no model listed is Qwen's own load, so memory is not judged then;
- the CPU not saturated: the `some avg60` figure in `/proc/pressure/cpu` at most 70%, or the
  1-minute load average when that file cannot be read.

A reading that cannot be taken never blocks. `send`, `answer` and `add` refuse then.
`--despite-load` goes ahead and is logged (so does a repo in `qwen-always`, below, and its row
says the repo may run Qwen at any time: no lead overrode anything); `send` and `answer` with
`--wait-room` wait up to 30 minutes for 3 minutes of room in a row, keeping the pane's idle
clock fresh meanwhile. `launch` starts the lead alone: no `qwen warm`, and each pane it would
have opened stays closed with `closed_load` set, so `mates add` reopens it later.

The 4 GB for Windows was checked against its own readings, one a minute, for the 83 loads from
2026-12-15 to 12-31. Of those that began with 4 GB or more, one took Windows to 0.1 GB within a
minute (12-18 15:09) and the others left about 3 GB or more; most took under 2 GB, the largest
10.6 GB. Of the 16 let through below 4 GB up to 12-24, 9 took it under 2. What Windows had packed
was not recorded then, so its two limits come from those drops and not from a trial. A second copy
of the model beside other work is another matter: on 2026-12-29 it took Windows from 7.1 to 1.8 GB
in 49 seconds.

A model already loaded is unloaded between replies once Windows has stayed under 4 GB free for 5
minutes, then left alone for 30 (`unload_if_windows_short`, a `windows-unload` row). The hold-off
is read from the `UNLOADED` file, so a restarted watcher keeps it.

A repo listed in `~/.config/mates/qwen-always` goes past the guard, except in those 30 minutes:
then `send`, `answer` and `add` wait for lasting room the same way and go ahead once the wait
ends (2026-12-22), and `launch` treats it like any other repo.

### The relays

`bin/qwen-relay` has four modes. The unix sockets it creates are mode 600.

| Mode | Runs | Listens on | Passes |
|---|---|---|---|
| `in` | inside a sandbox | TCP `127.0.0.1:11434` (Qwen) or `127.0.0.1:3128` (a build, or a hand launch's web) | bytes to the unix socket |
| `out` | outside, one per Qwen run | `ollama.sock` | the four model routes, one request per connection |
| `clip` | outside, one per Qwen run, if `pbcopy` exists | `clip.sock` | cleaned text to `pbcopy`; nothing comes back |
| `egress` | outside, one per runtime build | `egress.sock` | HTTPS `CONNECT` to the registry list, public addresses only |
| `egress --web` | outside, one per hand launch | `web.sock` | HTTPS `CONNECT` to any public address |

`qwen exec`, which runs checks, starts no relay at all.

### The retro timer

`deploy/mates-retro.timer` fires daily at 04:30 with `Persistent=true`, so a
missed run happens at the next start of the user's systemd.
`deploy/mates-retro.service` runs `%h/bin/mates retro`. The comment there quotes
owner rule: the daily retro runs at 4:30 AM if the computer is on, and if not, as soon as it can. [Section
6](#6-the-learning-loop) covers what it does.

## 3. A task's lifecycle

Every task goes round the same loop, driven by the lead's `mates` commands:

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false},
  "themeCSS": ".edgeLabel rect {opacity: 1}"}}%%
flowchart TD
    send["mates send<br/>the brief and its check"]
    work["Qwen works in its worktree"]
    wait["mates wait"]
    answer["mates answer"]
    check["mates check"]
    diff["mates diff<br/>the lead reads it"]
    back["mates answer --sendback<br/>with what to fix"]
    merge["mates merge"]
    send --> work --> wait
    wait -- "Qwen is done" --> check
    wait -- "Qwen asks" --> answer
    answer --> work
    check -- passes --> diff
    diff -- "looks right" --> merge
    check -- fails --> back
    diff -- "needs work" --> back
    back --> work
```

| Step | Who | What happens |
|---|---|---|
| `mates send` | lead | mates runs the check on the lead's current code first and refuses if it already passes (it would prove nothing). Then it resets Qwen's worktree and pastes the brief into a fresh chat. |
| Work | Qwen | Edits files in its worktree, inside the sandbox. Writes `.mates/question.md` to ask, or `.mates/done.md` when done, then stops. |
| `mates wait` | lead | Blocks until Qwen asks, finishes or goes idle, reading the pane's screen and OpenCode's database. |
| `mates answer` | lead | Pastes the answer into the same chat; Qwen goes on. |
| `mates check` | lead | Takes a snapshot of the worktree and runs the check on a copy of it, in a sandbox. |
| `mates diff` | lead | Shows that same snapshot's diff, with guard flags for anything risky. |
| `mates merge` | lead | Commits exactly the snapshot that passed the check and that the lead read, then resets the worktree. |

Each step checks what the step before it recorded. `merge` refuses unless the
check passed on the snapshot that `diff` showed, and it refuses risky flags
until the lead acknowledges them with `--ack`. Two more ways out: when the lead's
branch has moved, `mates sync` moves Qwen's work onto it (then check and diff
again); `mates discard` gives up on the task and keeps Qwen's work on a ref.

### Send

`mates send N --reason "<why Qwen>" [--summary "<line>"] [--files a,b]`
`[--include a.md,dir/] [--continue] [--check "<cmd>"] [--clear-box]`
`[--despite-load | --wait-room] "<text>"` (`mates/delegate.py:send`) refuses at once while
Claude comes first or turbo mode is on, except in a qwen-always repo (`chat.py:claude_first`,
[section 5](#5-routing)), and for entry 0, the hand-launched Qwen's worktree. Then it refuses,
in this order, when:

1. the pane is closed, gone, failed, or not running qwen (`_live_pane`);
2. OpenCode is replying (`busy`);
3. this would be a new task and 3 lead tasks are already open across all repos
   (`QWEN_TASK_CAP`, `_open_qwen_tasks`);
4. the pane is under 40 columns or 12 rows (`_refuse_narrow`); a narrow one is first widened
   the way `mates add` does (`_widen`: the lead gives way, never below a third of the window);
5. the input box holds text (`input_text`): the refusal prints it, and the same
   command with `--clear-box` deletes it (Backspace presses) and goes on. A box that cannot be
   read is read again for up to 30 s first, and until the pane is 2 minutes old, as qwen may
   still be freeing the card for the model (`_read_box`);
6. parallel is off and another pane in this repo has an open task;
7. the worktree has work that is not merged (`worktree_dirty`); the entry keeps
   `send_refused`, and a chat sent while that work is still there warns that it goes
   unchecked (`chat.py:_warn_unchecked`);
8. with `--include`: a path is absolute, leaves the repo, is missing, is or holds a
   symlink, lies in `.git`, `.mates` or `.claude/worktrees`, has a secret-looking name
   (`secretnames.py`, the same pattern as `bin/qwen-ignored`), or the files number more
   than 500 (`include.py:collect`);
9. with `--check`: the check passes on the lead's HEAD (it proves nothing), or cannot run there
   (exit 124, 126 or 127, pytest's 4 or 5, "command not found", "no tests ran", or Playwright's
   "Executable doesn't exist"). A red check whose output says a file or command is missing is
   sent with a warning (`review.py:missing_tool`; `mates check` warns the same way when such a
   check exits 0);
10. the machine lacks room for Qwen (`roomguard.py:load_guard`). It comes last, so a send
   refused for a cheaper reason logs no `--despite-load` row.

`send` stamps the entry's `idle_since` right after the first pane check (so the
reaper does not close the pane during a long base check). After a base check it
loads the state again and repeats the pane check and guards 2, 4, 5, 6 and 7 before
touching the worktree. It does the same after a `--wait-room` wait.

Then it:

- keeps any commits on `mates/qwen-N` that the lead lacks on a
  `refs/mates/discarded/` ref, and resets the worktree to the lead's HEAD
  (`_reset_worktree`). Qwen cannot commit, so this is the whole rebase;
- clears `.mates/done.md` and `.mates/question.md` (`clear_protocol`);
- with `--include` (owner decision, 2026-12-13: for working files a commit does not
  hold), copies the named files and folders from the lead's checkout into the worktree
  with git's own checkout, so a link Qwen left in the way is replaced, not followed
  (`include.py:place`). The files also go into an extra commit on the lead's HEAD, the
  task's `include_base` (kept on `refs/mates/include/<n>`). Check, diff, the guard flags
  and copy-back compare against it (`include.py:base_of`), so they show only what Qwen
  changed in those files. The base check runs on it too. A resend without `--include`
  carries the open task's includes again; `--include ""` drops them;
- opens a task record (`_task`). For an open task sent again, it logs the last
  attempt as `sent-back` and counts a new attempt. With `--check` it stores the
  command as the send check and marks the task red on base;
- pastes `/new` (a fresh chat per task) unless `--continue`, then the message
  (`_message`): `[from Claude] <text>`, a `Check: <cmd>` line when given, and
  the ask line (`ASK_SUFFIX`). The ask line tells Qwen to write
  `<worktree>/.mates/question.md` and stop if any name, file or expected result
  is not stated exactly, not to edit tests unless told, and to add no author or credit lines;
- pastes with `tmux load-buffer`, a bracketed `paste-buffer -p` and Enter
  (`paste`), then watches up to 30 s for the new OpenCode session id.

From the second attempt on, `send` and `answer --sendback` print a reminder:
if this one fails, discard the task and do it yourself (`_remind`). A
`--sendback` once the task has had 2 attempts is refused and names that rule
(`MAX_ATTEMPTS`). Sending the open task again with `send` is not refused, only reminded.

### The protocol

`bin/qwen-sandbox.md` tells Qwen that for a message starting `[from Claude]`:

- when done, it writes `.mates/done.md`, two lines: the files changed, and the
  test status (`passed`, `failed: <why>` or `could not run: <why>`), then stops;
- when unsure or stuck, it writes `.mates/question.md`, then stops;
- it never commits (git is read-only anyway).

Other messages are Wai's, and Qwen answers them in chat. `.mates/` is in the
repo's `info/exclude` (`session.py:EXCLUDES`), and a snapshot never takes
Qwen's edits there.

### Wait, and telling when Qwen is busy

`mates wait N [--timeout S]` (`mates/delegate.py:wait`) polls every 2 s and prints
one line:

| Output | When | Exit |
|---|---|---|
| `dead` | the pane is gone (marked closed if the lead pane is still there) | 0 |
| `failed` | qwen exited with an error | 0 |
| `question: <text>` | `question.md` exists and two polls in a row read not busy | 0 |
| `done: <text>` | `done.md` exists, same rule | 0 |
| `done: <text>` or `question: <text>`, then a `mates:` line | the file exists, the pane is still replying, and every user message since the file was written is OpenCode's own (after an automatic compaction it sends itself an empty message and "Continue if you have next steps, ..."): wait stops the pane first (`stop_pane`) and says whether it stopped | 0 |
| `idle` | no protocol file, and no reply running since the paste, two polls in a row | 0 |
| `stalled` | the pane reads busy, but OpenCode wrote no message or part in any session of the worktree for `STALL_S` (30 min), counted from the paste at the earliest (`delegate.py:_quiet_s`, `session.py:last_activity`); a `mates:` line on stderr says how long | 0 |
| `already-waiting: ...` | another `mates wait` holds this pane's wait lock (`wait_lock_path`): use its result | 0 |
| `timeout` | past `--timeout` (default 1800 s) | 1 |

`done`, `question`, `stalled`, `dead` and `failed` also go to Wai's phone when the `notify`
command is installed (`delegate.py:_notify`).

On `stalled`, the stderr line and the notification also give the 60-second CPU
pressure (`loadguard.py:stall_report`; the load average when it cannot be read,
"unreadable" when neither can), since a starved model looks like a stuck one.
From 55% pressure (`STALL_PRESSURE`), or a load average over 0.9 per core, the
line advises waiting again once the load drops. Below that, or with no reading,
it advises discarding the task, or `mates interrupt N` when no task is open.

The lead runs it in the background, one per pane, in an until-loop: only `timeout`
exits 1, so the loop ends on a real event. Its Monitor tool works too.

One busy rule, `mates/screen.py:busy`, is shared by send, answer, check, wait,
discard, runtime and the reaper:

1. OpenCode's spinner in the footer under the input box means busy: its progress glyphs (a run
   of `⬝` and `■`), "esc interrupt", or "esc again to interrupt" once one Escape has armed the
   interrupt (`_box_border`, `_spinner`; the footer lines are joined, since a narrow pane wraps
   the spinner).
2. With the input box on screen and mates' last paste over 30 s old
   (`PASTE_GRACE_S`), no spinner means not busy unless the database shows the
   chat mid-reply (`session.py:opencode_mid_reply`: the newest assistant message
   is not completed, or ended a step in tool calls without an error), written by
   the OpenCode now in the pane (after its process started) and within the last
   65 min (`MID_REPLY_S`, just past OpenCode's one-hour `headerTimeout`). A screen capture can miss the spinner between steps;
   a killed pane's unfinished reply must not read busy. `mates wait` then prints `idle`
   with a second line that says the reply was cut off and how to go on (`screen.idle_line`).
3. Otherwise OpenCode's database decides (`session.py:opencode_state`): idle if
   the newest message since the paste is a finished assistant reply that does
   not end in tool calls and is not a compaction; idle if nothing in the session
   changed for 300 s and the paste is older than that (a crashed OpenCode);
   busy otherwise.

`wait` needs two not-busy readings in a row, because one screen capture can
miss the spinner while OpenCode redraws.

`input_empty` reads the box: OpenCode's empty-box placeholder
(`Ask anything… "`), or nothing but blank `┃` rows above the box's status row.
Anything else reads as not empty, so mates never pastes over what Wai is
typing.

### Answer

`mates answer N [--sendback | --update] [--wait] [--clear-box]`
`[--despite-load | --wait-room] "<text>"` (`mates/delegate.py:answer`) passes the
same busy, size and empty-box guards as `send`. It reads
and clears the question file, records the question with its answer in the
task, and pastes `[from Claude] <text>` with the ask line into the same chat.

With `--sendback` it also logs the attempt as `sent-back`, starts a new attempt
and clears the review (the checked and diffed snapshots and the flags): this is
for notes after a failed check or a bad diff.

With `--update` it sends a change of the lead's own to an open task. The text goes in the
task's `updates`, not under Qwen's questions, and counts no attempt.

After `mates restart N` the task is marked restarted (`restarts.py:restart_cmd`): an
answer without `--sendback` still goes, and reminds the lead that the chat may have
lost the brief and that the rules ask for a `--sendback` restating the goal, files
and check. A sendback clears the mark.

A busy pane is refused, and the refusal prints the `mates answer N --wait ...` form to run
instead (with placeholders, since refusals are logged). `--wait` (`mates/chat.py:wait_idle`)
polls the same busy rule until two polls in a row read idle, then sends. It gives up after
`--wait-timeout S` (default: `mates wait`'s 1800 s) with exit 1, nothing sent. Every poll reads
the saved state again, and once the pane is idle every guard runs again on it: when the task
was merged, discarded, replaced or sent again meanwhile, the answer is refused. The load guard
runs only after the wait, so an override is logged once.

With no open task (owner decision, 2026-12-13) `answer` is a chat message (`mates/chat.py`):
the same load, busy and input-box guards, then `[from Claude] <text>` alone (the ask line
names `question.md` and tests, which a chat lacks). No question file is read, no attempt
counted, and `--sendback` and `--update` are refused. `wait N` on such a pane counts from
that paste (`chat_ts`) and ends like any wait, normally on `idle`. A `done.md` or
`question.md` left from an earlier task is still reported.

- A chat is refused while Claude comes first or turbo mode is on, by the condition `send`
  uses (`chat.py:claude_first`, with the same exemption for the qwen-always repos), unless
  the lead gives `--why-qwen "<specific reason>"` (owner rule, 2026-12-15: Claude first also
  covers lead-started work done by chat, unless it needs Qwen for a specific reason). Both
  chat options are refused on an open task.
- Every chat names its `--purpose "<few words>"`, one line of 1 to 120 characters. One
  `event: "chat"` row (route `pane`) has it as `summary`, with `message_chars` (the message's
  length) and `why_qwen` when given. The message itself is never logged.
- `mates answer N --close-chat "<result>" [--pieces "<list>"] [--checked "<check>"] [--share P]`
  ends the chat in the log (`chat.py:close`); the three options go in the row as `pieces`,
  `checked` and `qwen_share`, and a chat of 10 messages or more closed without them warns. One
  `event: "chat-result"` row with the result as `summary` and `chat_messages`, the chat
  messages since the last close. The count lives in the pane's saved entry (`chat_count`) and
  restarts at 0. It sends nothing and looks at no pane, load or usage. It refuses with no chat
  to close, while a task is open, and together with a text or any option of a message.
- A pane the idle close ends with a chat still open keeps `chat_unclosed`: the `idle-close`
  row gives its `chat_messages`, and each lead command names the chat (`chat.py:unclosed_notice`)
  until `--close-chat` records its result.

### Interrupt and new

`mates interrupt N` (`mates/panectl.py:interrupt`) stops the reply a pane is
generating with discard's two-Escape stop (`stop_pane`). An idle pane gets no keys
and exits 0; a stopped one exits 0; one still replying after the stop window exits
1. An open task stays open, for an answer or a sendback, and one `event:
"interrupt"` row (route `pane`) goes to the audit log, with the `--reason` given and `reply_s`,
the seconds since the lead's last message to the pane. There is no load guard: a
stop starts no generation.

`mates new N [--clear-box]` (`mates/panectl.py:new`) pastes `/new` alone, as `send`
does before a brief (`answer` would prefix it `[from Claude]`, which OpenCode reads
as chat). It refuses while a task is open (its brief lives in that session) and
while the pane is busy (`/new` on a busy pane leaves the old reply running), and
passes the size and input-box guards. OpenCode writes the new session's row only
with its first message, so the entry's `opencode_session` is cleared and the old
id kept as `left_session`; `busy` never reads that one as the pane's session, so a
`send --continue` that records it still waits on the new one.

### Check

`mates check N [-- <cmd>]` (`mates/review.py:check`) reuses the send check when no
command is given. It refuses while a live pane is replying, since Qwen could
change files mid-snapshot; a crashed, failed or closed pane's work stays
checkable. With no task (Wai's own work with Qwen), it opens a "direct" task
based on the merge base of the lead's HEAD and the pane's branch.

The snapshot (`mates/cli.py:snapshot`):

1. A temp index is seeded from the task base. `git add -A` adds every change in
   the worktree, untracked files too, then `.mates/` is put back as it was at
   the base. New objects go to a private quarantine folder
   (`GIT_OBJECT_DIRECTORY`), with the shared object store as an alternate.
2. `_verify_snapshot` re-reads every changed path from the worktree with no
   link followed on the way (`_read_nofollow`) and compares hashes; any mismatch
   refuses the snapshot. This defeats a sandbox process that swaps a file for a
   link to one of Wai's files while git reads it. Qwen cannot read Wai's files,
   so it cannot make the re-read match (audit finding 2).
3. Only then do the objects move into the shared store, which Qwen panes can
   read (`gitsafe.py:promote`).

The run (`mates/review.py:run_check`, also used by `send --check`):

- `_unpacked` writes the tree out with `checkout-index` into a fresh folder
  under `~/.local/state/mates/checks/`, which only Wai can write. It does not use
  `git archive`, so a Qwen-edited `.gitattributes` cannot drop files from the
  copy.
- `qwen exec -- sh -c <cmd>` runs with `QWEN_CHECK_DIR` set to that folder. The
  sandbox mounts only that folder, at `/work/check`, with no repo, no git dir, no
  relay and an empty OpenCode folder; the runtime and proof files come in
  read-only (`bin/qwen:run_sandboxed`). The folders above the snapshot are
  `/work` and `/`, so no file Qwen wrote above it (a `pytest.ini`, a
  `conftest.py`) can change what the check does. A check must not use git.
- After 1800 s the whole process group is killed and the check fails with
  status 124 (`CHECK_TIMEOUT_S`). SIGTERM or SIGHUP to `mates check` kills the
  check's process group too and removes the copy; a check also sweeps copies
  under `checks/` older than a day (left by a SIGKILL).
- `send --check` refuses a check that exits 0, 124, 126, 127 or (pytest usage
  error and no tests collected) 4 or 5, or prints "command not found", "file or
  directory not found" or "no tests ran": the test must be committed first.
- mates prints the exit status and the last 20 lines of output, control
  characters made visible.

Exit 0 records the snapshot as the task's `checked_tree` and the command as its
`check_cmd`. Any other exit clears `checked_tree`.

### Diff

`mates diff N [--part K]` (`mates/review.py:diff`) takes a fresh snapshot and prints, in this
order, the stat, the guard flags (`mates/guard.py:guard_flags`), each line that raised
`owner-quote` (these three with part 1 only) and the full diff against the task base (`--text`,
so a binary-looking file still shows). The worktree sits on the task base (send resets it there,
and sync moves both to the lead HEAD), so the diff and its flags hold only Qwen's changes. The
stat and flags come first because Claude Code may show the lead only the head of a long output.
Git text is decoded with `surrogateescape` (`gitsafe.py:_run`), so a binary diff or a file name
that is not UTF-8 neither crashes mates nor changes the bytes `_read_nofollow` opens; the
printed diff shows such bytes as U+FFFD, and a binary file gets a `binary` flag. For a task sent
with `--include`, the diff runs from its include base, so an included file shows only Qwen's
edits to it.

A diff longer than `DIFF_PART_CHARS` (25,000 characters, under the roughly
30,000 at which Claude Code cuts a tool output, leaving room for the stat and
flags) prints in parts: `mates diff N` prints part 1 and says how many parts
there are; `mates diff N --part K` prints part K. `diffed_tree` is stored only
once every part of that same snapshot has been printed (`diff_parts` in the task
record tracks which; a new snapshot resets it). It also says so when the diff
is not the checked snapshot.

| Flag | Raised for |
|---|---|
| `unnamed-file` | a file the brief's `--files` did not name, unless the repo lists it as a generated report and nothing else flags it |
| `test-file` | a test file (`tests/`, `test_*`, `*_test.*`, `*.test.*`, `*.spec.*` and the like) |
| `test-skipped` | an added skip, xfail or `.only(` in a test file |
| `assertion-removed` | a removed line holding an assertion, in a test file |
| `mates-dir` | anything under `.mates/` |
| `hook-path` | `.githooks/`, `.husky/`, the repo's `core.hooksPath`, or a file named `.git*` or `.lfsconfig` |
| `owner-side` | a file that runs as Wai or instructs a lead once merged: `.claude/`, `.mcp.json`, `CLAUDE.md`, `AGENTS.md`, `.envrc`, makefiles, `conftest.py`, `setup.py`, CI configs, editor tasks, package-manager configs (`OWNER_SIDE`), at the repo root or in any folder |
| `symlink` | a file whose new mode is a link, new or retargeted (git writes the mode on the `index` line when it did not change) |
| `exec-bit` | a file whose new mode is executable, new or unchanged |
| `binary` | a file git counts as binary (`--numstat`) |
| `runtime-input` | `.mates/runtime.sh`, a lockfile it names, or a manifest or lockfile such as `pyproject.toml` or `package.json` |
| `owner-quote` | an added line with a quoted string that credits the owner: owner, approved, decided, or the name saying, asking, signing or dated |
| `authorship` | an added line naming a model or AI (qwen, claude, gpt, llm and so on) |

The last two count only new text: a line removed elsewhere in the same diff and
re-added unchanged (a comment carried by a move) raises neither. The owner's name merely
near a quote raises nothing.

A repo lists report files its tools write in `<lead repo>/.mates/generated`, one path pattern a
line (`reviews/*-lint.txt`; `*` stays inside one folder; a file name that is all wildcards is
passed over). It is read from the lead's checkout, so Qwen cannot add to it, and it only leaves
such a file out of `unnamed-file` (`guard.py:generated_patterns`). The file still shows in the
diff.

A check often copies the lead's proof files into the tests folder, and Qwen runs it too. A plain
file that is byte for byte the proof file of the same name raises no `test-file`, `test-skipped` or
`unnamed-file` (`review.py:_proof_copies`). One changed byte, and it does.

### Merge

`mates merge N [-m "<message>"] [--ack kind:path,...]` (`mates/landing.py:merge`)
refuses unless:

- a check passed (`checked_tree` is set), and for a task sent with `--check`,
  the check that passed is that same command;
- `mates diff` ran on exactly that snapshot (`diffed_tree == checked_tree`); the refusal
  (`review.py:why_unread`) says whether files changed since the check (and which), whether
  parts of the diff are unread, and the commands to run in order;
- every `owner-side`, `symlink`, `exec-bit`, `hook-path` and `runtime-input` flag
  is named whole, kind and path, in `--ack` (`guard.py:needs_ack`; a `hook-path`
  flag on a `.gitignore` needs none, since it runs nothing). By path, so one ack
  for an expected `Makefile` does not cover a surprise `.envrc` in the same diff;
- when the check reads no proof file (its command names neither `$MATES_PROOFS`
  nor `.mates/proofs`; `guard.py:reads_proofs`), every `test-file` flag is named
  in `--ack` too: Qwen could have edited the test the check passes;
- Wai's own work comes with `-m`;
- the lead checkout is on a branch, still at the task base (otherwise: "lead
  moved: run mates sync"), with no uncommitted change in a path the merge
  touches.

Then it commits the checked tree on the base with `git commit-tree` and
fast-forwards the lead's branch (`merge --ff-only`, with attributes from the
base, so a merged `.gitattributes` triggers no filter as it lands). The message
is `-m`, or `mates qwen-N: <first sentence of the brief>` cut to 72 characters
(`commit_subject`). It logs the attempt as `accepted`, closes the task and
restarts the pane's idle clock; the task is closed in the saved state before the
log line is written, so a kill between them cannot leave it open on merged code.
A busy Qwen is stopped first (`_stop_reply`, as in discard), and merge refuses if
it will not stop. Edits Qwen made after the check are kept on a
`refs/mates/discarded/` ref, and the worktree is reset to the new commit.

`mates merge N --copy-back [-m "<summary>"] [--ack kind:path,...]` (owner decision,
2026-12-13) passes the same check, diff and ack gates, then copies the files Qwen
changed or added into the lead's checkout and deletes the ones it deleted. Nothing
is staged or committed, and the lead's branch stays where it was; the checkout need
not be on a branch. It refuses, naming the file and copying nothing, when a target
in the checkout is no longer as the task's base has it (the lead's own edit since),
or is a link or submodule (`include.py:plan_copy_back`). It then closes the task as
merge does and resets the worktree to the lead's HEAD. A task sent with `--include`
can only close this way: a plain merge would commit the included files.

### Sync

When the lead has moved, `mates sync N` (`mates/landing.py:sync`) commits a
snapshot on the old base and merges it with the lead's HEAD in memory
(`git merge-tree --write-tree`). On a conflict it prints `conflict` and the
paths and changes nothing. Otherwise it resets the worktree to the lead's HEAD,
writes the merged tree into it, moves the task base and clears the review:
check and diff again. Like merge, it stops a busy Qwen first and refuses if it
cannot. A task sent with `--include` cannot sync: discard it and send it again.
Qwen's work goes on a ref before the reset; the ref is removed once the
sync completes, and stays if writing fails halfway.

### Discard

`mates discard N (--share P | --fixed --share P | --failed | --withdrawn --cause "<why>")` (`mates/landing.py:discard`)
needs the share of the task Qwen completed whenever a task is open, so no
escalation is logged without one; the refusal points to `--fixed` for Qwen work
the lead finishes. `--fixed` is refused until `mates diff` has shown every part of the
worktree as it is now. It first stops a busy Qwen
(`stop_pane`, shared with `wait`): one Escape, then a second once the footer
says "esc again to interrupt" (OpenCode's first press only arms the interrupt,
and a second press sent too soon is lost) or after 3 s, then up to 20 s for two
not-busy readings in a row. If Qwen keeps replying, discard refuses and changes
nothing. (A Qwen once kept editing a reset worktree for hours.) Then it keeps the work on
`refs/mates/discarded/<n>-<time>` (`keep_work`), resets the worktree to the
lead's HEAD, and logs the task as `escalated`, `accepted-with-fixes` with
`--fixed`, `failed` (share 0) with `--failed`, or `withdrawn` with `--withdrawn
--cause "<why>"` (pulled for a cause outside Qwen, such as CPU load or a restart;
not a Qwen failure). A task never sent (no attempt)
is logged `unsent` and needs no `--share`, so probes do not count as Qwen failures.

`mates remove N --force` also closes an open task, logged as `failed`, after
keeping a snapshot on a ref (`panes.py:remove`).

## 4. State and files

| Path | What | Written by |
|---|---|---|
| `~/.claude/mates/sessions/<key>.json` | the per-repo state, with a `.lock` beside it | `session.py:save`, `update`, `drop` |
| `~/.claude/mates/log.jsonl` | the audit log, mode 600 | `logrec.py:append` |
| `~/.claude/mates/wall-away` | when the last text from the wall away from home was typed | `away.py` |
| `~/.claude/mates/log-remind/<session>.json` | how much a lead has written since its last log entry | `logremind.py` |
| `~/.claude/mates/retros/<day>.md` | one retro per day | `retro.py:run_day` |
| `~/.claude/mates/worktrees.jsonl` | each finished worktree that was removed | `worktrees.py:_remove` |
| `~/.claude/mates/sent/<key>/<day>.jsonl` | the briefs and answers sent to Qwen, by UTC day | `delegate.py:_log_sent` |
| `~/.claude/mates/feedback.jsonl` | where mates got in a lead's way: `mates feedback`, and every refusal of a lead command | `feedback.py` |
| `<repo>/.claude/worktrees/mates-qwen-<n>/` | Qwen pane n's worktree | `session.py:ensure_worktree` |
| branch `mates/qwen-<n>` | its branch | the same |
| `refs/mates/discarded/<n>-<YYYYmmdd-HHMMSS>` | kept work | `tasklog.py:_keep` |
| `refs/mates/include/<n>` | the commit holding a task's `--include` files | `include.py` |
| `<worktree>/.mates/done.md`, `question.md` | the protocol files | Qwen |
| `<repo>/.mates/runtime.sh` | the runtime recipe, committed with `git add -f` | the lead |
| `~/.config/mates/runtime/<key>.sh` | the recipe of a public repo that keeps `.mates/` out of git | the lead |
| `<repo>/.mates/generated` | patterns of report files that raise no `unnamed-file` flag | the lead |
| `<repo>/.mates/proofs/` | proof files that checks read | the lead |
| `~/.local/state/mates/runtimes/<repo folder>/<hash>/` | built runtimes, with `<hash>.ok`, `.log` and `.lock` | `runtime.py:ensure_runtime` |
| `~/.local/state/mates/checks/` | unpacked check snapshots, removed after each check | `review.py:_unpacked` |
| `~/.local/state/mates/reap-<key>.lock` | one reaper per repo | `reaper.py:reap` |
| `~/.local/state/mates/task-cap.lock`, `wait-<key>-<n>.lock` | the machine-wide task count; one `mates wait` per pane | `delegate.py` |
| `~/.local/state/mates/brief/<key>/<n>/` | the brief and the lead's prices for pane n's side panel | `launch.py:brief_dir` |
| `~/.config/mates/qwen-always` | repos whose lead may use Qwen at any time, one path a line | Wai |
| `~/.config/mates/qwen-never` | repos where the owner allows no Qwen, one path a line | the lead, on Wai's word |
| `~/.local/state/qwen/opencode/<key>/` | the repo's OpenCode state, shared by its worktrees | OpenCode, inside the sandbox |
| `~/.config/qwen/copy-in`, `digests/` | the copy-in list and the CLAUDE.md digests | Wai, `bin/qwen` |
| `mates/lead-lessons.md` in the mates checkout | the lessons | `retro.py:run_day` |
| `OPEN-QUESTIONS.md` in the mates checkout (gitignored) | retro proposals | `retro.py:append_proposals` |

### The per-repo state

`session.py:save` writes the state atomically (temp file, fsync, rename) under
an exclusive `flock`. It never drops an entry: one on disk that the caller's
copy lacks is kept, and a pane that is gone is marked closed rather than
removed. Only `mates remove` deletes an entry (`session.py:drop`).

`save` writes the caller's whole copy, so only a command that does not run long may use it
(`launch`, `start`, `add`, `remove`, The Envoy's launch). Every command that works for minutes
(`check`, `runtime`, `send --check`, `merge`, `sync`, `discard`, `wait`, the reaper) changes the
state through `session.py:update`, which re-reads the file under the lock: `cli.py:_change`
rewrites one entry, and only the fields that command owns (a task's check fields, its base and
review, its close, the entry's `idle_since`, `runtime`; `parallel` and the top-level `runtime`
for their own commands). Writing the stale copy once lost a task sent to another pane meanwhile
and reverted `parallel on`.

| Level | Fields |
|---|---|
| Top | `root`, `claude_session`, `claude_title` (`mates <repo name>`), `parallel` (default off), `widths` (pane order top to bottom with widths; only the lead's width is restored), `runtime`, `qwens` |
| Qwen entry | `n`, `worktree`, `branch`, `opencode_session`, `closed`, `idle_since`, `runtime`, `lead_since`, `task`, `hand` (entry 0) |
| Qwen entry, when it applies | `closed_idle`, `closed_load`, `left_session`, `send_refused`, `chat_ts`, `chat_count`, `chat_unclosed` |
| Task (`tasklog.py:_task`) | `id`, `summary`, `reason`, `files`, `base`, `direct`, `attempts`, `opencode_session`, `questions`, `updates` |
| Task, times | `sent_ts`, `attempt_ts`, `paste_ts`, `restarted_at` |
| Task, check and review | `check_cmd`, `send_check`, `red_on_base`, `checked_tree`, `diffed_tree`, `diff_parts`, `flags` |
| Task, sent with `--include` | `includes` (the paths given), `include_base` (the commit holding them) |

### Worktrees and branches

`session.py:ensure_worktree` creates `.claude/worktrees/mates-qwen-<n>` on
branch `mates/qwen-<n>`, starting at the lead's HEAD, and adds `.mates/` and
`/.claude/worktrees/` to the repo's `info/exclude`. Qwen's git is read-only, so
the branch moves only when mates moves it: `send`, `merge`, `sync` and
`discard` reset it. Work that would otherwise be lost goes to a
`refs/mates/discarded/` ref first.

### The runtime

Qwen's sandbox has `/usr` (python3, node, npm, git) and nothing installed for
the repo. The lead commits a recipe, `.mates/runtime.sh`, whose
`# lockfiles:` line names the files the build may see. A public repo, which keeps
`.mates/` out of git, has it at `~/.config/mates/runtime/<key>.sh` instead
(`runtime.py:local_script`).

- The runtime hash is the first 16 hex digits of a sha256 over the script and
  each named lockfile, read from a commit (`runtime.py:runtime_hash`).
- `runtime.py:ensure_runtime` builds once, under a lock, straight at the final
  path. Afterwards it removes group and other write permission (`_seal`),
  refuses an `env` file that is a link, not a plain file, or over 64 KiB
  (`runtime_env`), and marks the build done with `<hash>.ok`. A build that runs
  over 1800 s fails.
- Every folder up to `/` must be writable only by Wai (`fsutil.py:private_dir`),
  since the runtime's `PATH` runs in every pane and check.
- `KEY=VALUE` lines in `$MATES_RUNTIME/env` are set in the Qwen sandbox and in
  checks; a `PATH=` line goes in front (`bin/qwen:run_sandboxed`).
- `mates runtime --reason` (`restarts.py:runtime_cmd`) is the only command that
  builds. It logs route `runtime` and restarts the idle Qwen panes on the new
  runtime with their chat kept (`_restart_pane`). A launch only looks up an
  existing build.

This repo's own `.mates/runtime.sh` installs pytest, ruff and shellcheck into a
venv.

### Proof files

`<lead repo>/.mates/proofs/`, when it exists, is mounted read-only at
`/opt/proofs` (`$MATES_PROOFS`) in every Qwen pane and every check
(`launch.py:qwen_cmd`, `run_check`). It lives in the lead repo, not the worktree,
so Qwen cannot edit the proof its check reads; `bin/qwen` refuses a proofs
folder inside the repo Qwen writes. A pane mounts the folder only if it exists when the
pane starts, so `send` refuses a check that reads the proofs in a pane opened before
that, and names `mates restart N` (`restarts.py:refuse_unmounted_proofs`).

### The audit log

`~/.claude/mates/log.jsonl` holds one JSON object per line, appended with
`O_APPEND`, mode 600. Every line goes through `logrec.py:write` (makes the
folder, validates, appends). `logrec.py:validate` refuses unknown fields, a missing
required field (`repo`, `task_id`, `summary`, `route`, `reason`, `outcome`),
or an unknown route or outcome. `ts` is UTC.

- Routes: `qwen`, `claude-self`, `claude-subagent`, `runtime`, `pane`,
  `parallel`.
- Outcomes: `accepted`, `accepted-with-fixes`, `sent-back`, `escalated`,
  `failed`, `closed`, `started` (a follower at launch, or a Qwen task at `send`), `unsent` (a task
  discarded before Qwen got it), `withdrawn` (`discard --withdrawn --cause`: pulled
  for a cause outside Qwen, such as CPU load or a restart; not a Qwen failure).
- Every row of a finished Qwen attempt also records `base` (the commit the task was sent on) and
  `lead_moved` (whether the lead's HEAD moved since the send).
- A row's `flags` cover only Qwen's own changes. They are the flags of the last
  `mates diff`, or, when none ran, flags taken from the worktree
  (`tasklog.py:own_flags`): the diff runs from the task base, or from the
  worktree's HEAD once mates has moved it onto a later lead commit (a resend
  resets it before the row is logged), so the lead's commits since the send
  never count as Qwen's. Discard takes them before its reset wipes Qwen's
  edits; sync moves the base with the merged-in lead HEAD.

Each finished Qwen attempt is one line (`tasklog.py:log_attempt`):

| Field | Meaning |
|---|---|
| `ts` | when, in UTC |
| `repo`, `task_id`, `pane` | which repo, task and pane |
| `summary`, `reason` | the brief's first line; why Qwen |
| `attempts`, `outcome` | the attempt count, and how this attempt ended |
| `check`, `check_sha` | the task's check command (the send check when a review cleared it), and its sha256 |
| `send_check` | the command sent with `mates send --check`; `check` is blanked when a review clears, so this is the one that survives |
| `red_on_base` | the check failed on the base at send |
| `tree` | the checked snapshot |
| `full_diff_read` | the lead diffed exactly the checked snapshot |
| `qwen_share` | when the task ends: the share of it Qwen completed, 0 to 100, weighed by difficulty; a merge logs 100 |
| `cause` | why a task was withdrawn (`discard --withdrawn --cause`) |
| `flags` | the guard flags on Qwen's own changes (never the lead's commits since the send) |
| `why`, `long_window` | a log-route row: the routing reason from the short list; `true` when the long-window warning fired |
| `back_to_back` | a log-route row under 30 s after the previous one, with 0 lead tokens: that row took the window |
| `no_qwen` | a log-route row: `true` in a repo listed in `~/.config/mates/qwen-never` (`loadguard.py:qwen_never`) |
| `checked` | a log-route row: the check the lead ran before it (`--checked`), or `none: <why>` |
| `questions`, `updates` | Qwen's questions with the answers; changes the lead sent mid-task |
| `worker_wall_s` | seconds from the attempt's start to Qwen's last reply |
| `worker_stalled_s` | of those, seconds in silences of over 10 minutes with no OpenCode write (a hung stream, a timeout): infrastructure, not Qwen's work |
| `worker_tokens`, `compactions` | summed over every OpenCode session in the worktree since the attempt began (`session.py:opencode_usage`) |
| `worker_tokens` (follower close) | a `claude-subagent` row closing a `started` one: the follower's number, or `"unmeasured"` |
| `tokens_before` (follower close) | on a resumed run: the number at the close before it; the difference is what the run added |
| `review`, `over_line` (follower) | a start's `--review NAME#PR`; true when it went over the pace line (`overline.py`) |
| `model` (follower) | a `claude-subagent` start's `--model` (required); its close's `--model`, or the start's when none is given |
| `answered_by` | the sorted, distinct `modelID` of the attempt's assistant messages (`session.py:opencode_models`); null when the database cannot be read |
| `lead_input`, `lead_cache_write`, `lead_output`, `lead_tokens`, `lead_cache_read` | the lead's tokens on assistant messages whose tool call ran `mates <command> N`, from the same transcript reading (`session.py:lead_usage`); `lead_tokens` is the sum of the first three, `lead_cache_read` is counted apart. The window starts when this attempt was sent (`send`, or `answer --sendback`, sets the pane's `lead_since`), not at the pane's previous log line. Rough by design; all null with no transcript |

Other lines: `runtime` (the files, the hash, the panes restarted), `parallel`, `pane` (an `event`:
`idle-close`, `windows-unload`, `refit`, `despite-load`, `interrupt`, `chat`, `chat-result`,
`restart`: the machine booted at `ts`, one row per boot (`boot`: the kernel's id of it, as the boot
time read back can drift), whose `repos` names every repo where mates has started since, `boots.py`;
the retro's stretches with no rows name it), and `claude-self` or
`claude-subagent` from `mates log-route <route> "<summary>" "<reason>" [--outcome O] [--model NAME]
[--worker-tokens N | --tokens-why "<reason>"] [--for TASK_ID] [--share P] [--resumes ID] [--checked
"<check>"] [--why W]`. A log-route line adds `model` (the follower's model), `worker_tokens` (the
follower's own tokens, from its completion notice) and `for_task` (the Qwen task a takeover
finishes, or the `started` row this one closes) when given. A follower's close (a `claude-subagent`
row whose `--for` names a `started` row) always carries `worker_tokens`: without `--worker-tokens`
it is logged as `"unmeasured"` with a stderr line asking for the number from the follower's
completion notice, and so is `--worker-tokens 0` on accepted work (a follower that failed or was
withdrawn may never have run: its 0 stands). A review that ran as a process of its own gives no
notice: its count, and `worker_wall_s`, come from its transcript, found by the pull request and the
commit that the rows name (`reviewtokens.py`). `--tokens-why` says why there is no count, kept as
`tokens_why`, in place of the warning. A follower's start must give `--model`, recorded as `model`;
its close without `--model` copies the start's, and one whose `--model` differs from the start's
warns on stderr, naming both. An accepted `claude-subagent` close without `--checked` (the check
the lead ran itself, recorded as `checked`), or any close of that route without it whose summary
says "claims" or "claimed", warns on stderr and is still logged. So does an accepted `claude-self`
row without `--checked`, unless its `--why` is `look-only`; `--checked "none: <why>"` says nothing
could be checked. Three more lines on stderr, the row logged all the same (`logwarn.py`): an
accepted row that says its work was dropped or a check is pending or running
(`warn_unfinished`); `--why
owner-rule` in a repo not marked as using no Qwen (`explain_owner_rule`); new work of the lead's
own while Claude comes first and follower slots are free, unless its reason speaks of followers
(`warn_kept_from_followers`). A follower's start is refused, with nothing logged, when no slot is
free (`followerlog.py:refuse_start`: `usage.py:closed_why` of `follower_slots`, so followers
off, day 1, a full window, or every slot taken by open starts in any repo; for work the chat chose
itself also a slot kept for a chat that comes first: [The Envoy](#the-envoy)); the message names
why and says to give the work to Qwen or do it itself. Every log-route line adds the lead's cost
fields counted over every assistant message since this repo's last log line that measured the
lead's tokens (`logrec.py:last_ts`: `lead_tokens` is a number, 0 included), or since the session
began when there is none. Lines that measure none (a chat, its result, an interrupt, a Qwen start,
an `unmeasured` line) are passed over, so the tokens before them reach the next line that measures.
The transcript is this lead's own session, named by `CLAUDE_CODE_SESSION_ID`
(`panes.py:lead_transcript`), else the title lookup. `lead_measure` says which window was used:
`since the previous row`, `since the session began`, or `unmeasured` (no transcript found; the cost
fields are then null). A `claude-self` or `claude-subagent` row whose window spans over an hour
(`LONG_WINDOW_S`) gets a warning to log the work in between first, so one small task does not carry
hours of unlogged work (not a follower's close measured from its own start); the row records that
the warning fired as `long_window: true` (absent otherwise). A takeover's window starts before its
Qwen task's closing line, since the lead fixes Qwen's diff before it discards. That window can
include tokens a Qwen row already counted, so compare rows, do not sum them. A `claude-subagent` or
`claude-self` line also records `followers`: the `mates followers` switch (`on`, `off` or
`endgame`), the usage day (1-7), whether Claude-first was in force (`claude_first`) and how far
usage was under the pace line (`under_pace`, % of the week) when it was logged. A follower logs
`--outcome started` at launch and its close names that row with `--for`; while a started row is
open, a same-route line without `--for` is refused, so no follower is counted twice. A start is
closed once: a second close is refused (`followerlog.py`). A count that comes later goes into the
close row with `mates log-tokens ID N`, and a wrong one is replaced with `--why "<why>"`: the old
count stays in `correction`, and `tokens_before` follows in the runs resumed after it. That, a fix
after a merge and a repo added to a restart row are the only changes made to a logged row
(`logrec.py:amend`, under the lock every append takes). A
resumed run logs its own start with `--resumes ID` (field `resumes`), so it holds a slot; with
nothing logged since that run closed, a reminder asks for the lead's rework. A close whose summary
shares no word with its start's warns that it may name the wrong row. A takeover `--for` an
escalated Qwen task prints a pointer to `discard --fixed`. A fix made after the merge is logged
`--for <task id> --share P` and changes the merged row to `accepted-with-fixes` with that share
(`takeover.py`); without `--share` it is refused, and so is a `claude-self` row within 60 s of a
merge that says neither `--for <id>` nor `--for none`. Two more stderr checks, neither of which
refuses the row: a row whose summary equals this repo's previous row's warns; a `claude-self` or
`claude-subagent` row without `--why` gets a hint listing the choices. `--why` is one of `visual`,
`no-check`, `look-only`, `load`, `few-line`, `design`, `claude-first` (the Claude-first rule while
Claude usage is plentiful), `owner-rule` (Wai allows no Qwen for that repo or work), `ops` (a
release, a service step, noting an answer of hers), and is recorded as `why`; the free-text reason
stays. `claude-first` on new work while Claude does not come first in that repo is refused, with
the reasons that fit (`logwarn.py:refuse_claude_first`); a row for finished work passes when Claude
came first at the row before it. `mates log` ends with one line listing the follower `started` rows
of every repo that no later row closes, each as its repo and id ("warrz 6710e3362ea9"), with no age
limit (only `mates followers` keeps the 24 hour window), so a lead can close a dropped one. A row
logged under 30 s after the previous one warns to log each task when it ends; when its lead tokens
come out 0 or unmeasured, the warning says the previous row took the whole window. `mates log`
skips lines that are not JSON objects.

A lead that writes a lot and logs nothing is reminded: `launch` puts a `UserPromptSubmit` hook in
the `--settings` of every lead it starts (`logremind.py:settings`; not of The Envoy or a chat that
ran `mates start`). After each 100,000 output tokens since the repo's last row, `mates`' own rows
aside, the lead's next prompt carries one line that says so, and `log-remind/told.jsonl` keeps when,
for the retro. A chat counts from its first prompt with the hook. The hook reads only what the
transcript gained since the last prompt, stops after 2 s, and on any error says nothing and exits 0,
since exit code 2 would drop the prompt.

### Finished worktrees

The nightly run starts with `worktrees.py`, which removes finished git worktrees in every repo below
`~/src`, whoever made them (owner rules, 2026-12-22 and 2026-12-29). One is finished when all of
these hold, and any check that fails or gives no answer keeps it:

- it is on a branch, not locked, not one of mates' own, and was made or last committed to over a day
  ago;
- no process sits in it, and no systemd unit names it;
- its commits are on origin's main branch, also as cherry-picks, or its last commit is the head of a
  merged pull request; and no pull request of its branch is open;
- it has no changed or untracked files, and no ignored ones but what tools make again
  (`node_modules`, `.venv`, `dist` and the like).

It goes with a plain `git worktree remove`, never `--force`. The branch stays, and each removal is a
line in `~/.claude/mates/worktrees.jsonl`. Private folders are left out. `mates worktrees --all`
says why each other one stays.

### Retros and lessons

Each retro writes `~/.claude/mates/retros/<day>.md`. The lessons live in
`mates/lead-lessons.md` in the mates checkout, under `### <group>` headings.
[Section 6](#6-the-learning-loop) has the details.

## 5. Routing

Every task goes one of three ways:

| Route | Who does the work | Logged by |
|---|---|---|
| `qwen` | a Qwen pane | `send` through `merge` or `discard` |
| `claude-self` | the lead itself | `mates log-route claude-self` |
| `claude-subagent` | a Claude follower: a subagent from the lead's own Agent tool | `mates log-route claude-subagent` |

The rules are prompt text in `mates/lead.md`, which is part of every lead's
system prompt; the code enforces the parts it can. The owner's rule, as `mates/lead.md`
states it: hand everything with a clear auditable outcome to Qwen; complex reasoning
with divergent outcomes goes to Claude.

- Claude first: while `mates followers` says so (more than a day of usage under the pace line,
  or the endgame with followers on), every task goes to Claude subagents. `send` refuses, and
  so does a chat without `--why-qwen` (`chat.py:claude_first`). A repo in
  `~/.config/mates/qwen-always` is exempt. The rules below hold the rest of the time.
- The order: Qwen when a red check proves the task and the hand-off (brief, check, review
  and merge) costs less than doing it; else a Claude follower on the cheapest model that can
  do it; else the lead. An idle pane is no reason to send work. A few-line edit with a cheap
  check goes to Qwen when the lead has other work meanwhile. Judgement calls with no check
  that defines done, and measurement runs with no code to write, stay with the lead.
- No check, no Qwen. A clear auditable outcome means a check the lead wrote
  that fails on the base; tests Qwen writes don't count, since Qwen would grade
  itself. The code backs this: `send --check` refuses a check that passes or
  cannot run on the base, and `merge` refuses when the check that passed is not
  the send check (`delegate.py:send`, `merge`).
- Qwen implements and the lead designs: work that needs a design decision
  stays with the lead.
- After two failed tries the lead discards the task and does it itself
  (`tasklog.py:_remind`).

### The 3-task cap

At most three open lead tasks run across every repo on the machine
(`cli.py:QWEN_TASK_CAP`). `_open_qwen_tasks` counts them from every saved state:
a task that is not Wai's own work, on a pane that is not closed. Sending an open
task again does not count twice. `send` refuses early on the count, then counts
again and writes the task under one machine-wide `flock`
(`delegate.py:cap_lock_path`), so two leads sending at once cannot both take the last
slot. The code comment gives the reason: the server
has one model slot, and with 5 panes each reply waited about 7.5 minutes. Wai
chose the cap of 3 on 2026-11-13 ([`docs/archaeology.md`](docs/archaeology.md)).

### Parallel

Each repo's state has `parallel`, off by default (`session.py:PARALLEL_DEFAULT`,
because the two-pane test in [`docs/mates-probe.md`](docs/mates-probe.md) was
not passed). While it is off, `send` refuses when another pane in the repo has
an open task. `mates parallel on|off --reason "<why>"` flips it and logs route
`parallel`.

### Claude followers

Followers are subagents from the lead's own Agent tool, for complex problems
that need judgement or for more throughput when Qwen's slot is full.
`mates/lead.md` tells the lead to run `mates followers` before each one, to pick
the cheapest model that can do the task, to brief it like Qwen, to check what it
returns itself, and to log it as `claude-subagent`. While `mates followers`
says on, the lead should run independent work in parallel followers. When it
says off, the lead keeps working: only new subagents stop. Qwen is never paced
(owner rule, 2026-11-20: Qwen is always allowed as a follower and needs no pace), so
the line opens with "Qwen followers: always on, no pace, except while Claude comes first" and
each state names Claude followers; while they are off, Qwen takes what a Claude follower would have
had, whenever a red check proves it done. A bare "followers off" read as Qwen off
too: both leads sent Qwen nothing from 11-19 13:20 to 11-20 01:30.

Wai can let one chat's reviews go over the pace line (`overline.py`; owner rule, 2027-01-02):
`mates over-line --repo DIR --of PROJECT --until "..." --words "..."` saves it once `wai_said.py`
finds her words, for 7 days at most, and `--end` ends it sooner. That chat then starts a review with
`log-route ... --review PROJECT#NUMBER`, up to 4 followers of its own at once. Such a row has
`over_line` and holds no slot of the switch, so the other chats and the chat's other followers are
let in as before. The 5-hour window counts all of them. Reviews stop 3% of the week under the line
of Wai's own prompts (`usage.py:prompt_line`, as in `pace-cap.py`), so they never block her typing.
`mates followers` says all this in every repo.

`mates followers --wait` looks once a minute and returns once one may start (exit 0), or after
`--minutes` (60) with exit 1. It keeps asking for a slot for a chat's own work, and returns at once
when that work may not go on.

In the endgame, the last 3 hours before the weekly reset, `mates followers`
says "endgame". There is no pace line then: what is left of the week is spent at
will on productive work the lead may choose itself (anything short of a major
rework; owner rule, 2026-12-28), with model cost counted low,
until the week reaches 99.5 % (`TOP`; the last half percent is kept for the
auto-fixer) or the 5-hour window fills. Every task goes to Claude subagents then
(`send` refuses: "turbo mode"). The lead runs that work in parallel
followers and picks the model by quality and speed rather than price.

`mates/usage.py:headroom` decides on or off from the statusline's usage cache
(`~/.claude/cache/statusline_usage.json`):

$$\text{allowed} = 95 \cdot \tfrac{e}{7\ \text{days}},\qquad \text{left} = \text{allowed} - \text{used}$$

$$\text{aggr} = \text{clamp}\left(\tfrac{\text{left}}{95/7}\right) \cdot
\text{clamp}\left(\tfrac{90 - \text{five}}{90 - 25}\right),\qquad
\text{followers} = \text{round}(4 \cdot \text{aggr})$$

Here $e$ is the time since the 7-day window began, so the pace line rises
smoothly, with no step at midnight; every value is a percentage of the week's
usage, and clamp limits to 0..1. Aggressiveness is full one day's share
($95/7 \approx 13.6$) under the line and falls to none at the line; the rolling
5-hour window gives full room up to 25 % used (`FIVE_HOUR_EASY`) and none at
90 % (`FIVE_HOUR_MAX`). Up to
`followers` (0 to `MAX_FOLLOWERS`, 4, while room is partial) Claude
followers may run at once across every repo; at full room (the pace factor and the
5-hour factor both 1) there is no limit (`NO_LIMIT`, 99, stands in for any number;
owner rule, 2026-12-22). Day 1 of the week has none. In the
endgame the pace factor is 1 below 99.5 % and 0 at it.
A cache that is missing, unreadable or over
10 minutes old means off (`read`).

That max is machine-wide, not per lead. `mates followers` takes off the followers still open in
every repo (`panes.py:follower_slots`, reading the log through `logrec.py:open_followers`): a
`claude-subagent` row with outcome `started` that no row closes with `for_task`. Only starts from
the last 24 hours (`FOLLOWER_START_MAX_AGE_S`) count, so a close that was never logged does not
hold a slot forever. The line says how many more may start, the max, and how many are open, where,
and by start row id, so a lead can close one whose close it dropped ("2 more may start now (up to 4
at once; 2 open: warrz 1 (6710e3362ea9), spire 1 (754caf048160))"); it never goes below 0.
`usage.py:headroom` stays a pure function of the usage data. `mates followers` exits 0 when at
least one more may start, 1 otherwise. On 12-07, 8 followers were open across three repos against a
max of 4, because each lead counted only its own. A chat on work it chose itself leaves a slot for
each chat that comes first; what Wai asked for is not limited so
([The Envoy](#the-envoy)).

When none may start, the line opens with "off" and why, never "on" or "endgame"
(`usage.py:closed_why`): "off (every slot taken: <open list>)" when the switch
allows some but open starts take them all, and in the endgame "off (window full)"
when the week has reached 99.5 % or the 5-hour window is full. Outside the endgame the reason says
which limit holds and what a follower needs (`usage.py:_too_little`): 1.7% under the pace line
with the 5-hour window up to 25% used, more as it fills, none above 81%. The endgame line
drops "spend what is left at will", which read as leave to start one.
`log-route claude-subagent --outcome started` is refused in the same cases (see
[the audit log](#the-audit-log)); when open starts hold every slot, the refusal names
those 3 to 24 hours old as probably finished and says how to close them (older ones hold no slot).

The switch is the same for every project (owner rule, 2026-12-26). When Wai has snoozed the pace
cap (`pace-snooze`), the line opens by saying so: the lead works on through the paced limits,
and Claude followers still follow the switch. A follower row records the snooze as
`snoozed_until`, the projects a slot was kept for as `kept`, and whether the count was for the
chat's own work as `own`, with `own_since`, when that work was allowed to start, and `own_step` for
a step of the ladder (`followerlog.py:switch_now`).

(Owner rules: followers since 2026-11-16, off above 75 % of the 5-hour window, 90 % since
2026-12-08; the linear line and the dial since 2026-12-01.)

## 6. The learning loop

Once a day a no-tools Claude reviews the log and the messages sent to Qwen,
and the code turns its answer into lessons that every lead loads.

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false},
  "themeCSS": ".edgeLabel rect {opacity: 1}"}}%%
flowchart TD
    timer["systemd timer, 04:30"] --> retro["mates retro"]
    day["The day: log, messages to Qwen,<br/>gaps, friction"] --> retro
    known["Already known: rules, lessons,<br/>decisions, last 7 retros"] --> retro
    retro --> claude["claude -p, no tools"]
    claude --> answer["One JSON answer"]
    answer --> apply["Code applies it: caps,<br/>lesson guard, groups"]
    apply --> lessons["mates/lead-lessons.md"]
    apply --> file["retros/day.md"]
    apply --> questions["OPEN-QUESTIONS.md"]
    lessons --> prompt["Every lead's system prompt"]
```

### Which days

With no `--date`, the retro covers every log day before today (UTC) that has
no retro file, oldest first, so a late or missed run, or a manual `--date` run,
loses nothing (`retro.py:_days`). `--date` refuses today and later (the day is
not over). One retro runs at a time (`retro.lock`).

### What it reads

For each day, `retro.py:_prompt` builds the prompt from:

- the instructions in `mates/prompts/retro.md`;
- `mates/lead.md`, Wai's answered decisions and the open questions, so it proposes nothing
  already settled or asked (`_context`);
- the current lessons, numbered, under their groups;
- the last 7 retros;
- the day's log lines, cleaned (`clean`): `detail` is dropped (it held check
  output, which Qwen's code wrote), questions are cut to the answers, and flags
  to their kind, since the paths are Qwen's choice;
- the stretches of over 4 hours in which a lead logged nothing though it worked, each with its
  active minutes, the tokens it wrote and when it was reminded to log (`retrogaps.py:gap_lines`;
  under 5,000 tokens is left out, and so is The Envoy, which only routes);
- the cloud boxes started that day (`boxends.py:day_lines`), so that it can judge the rule on
  heavy work: `mates cloud start` notes them itself, no lead has to say where a run went. Each line
  has the box's label, how it ended and the log rows that rest on it;
- where mates got in the leads' way that day: `mates feedback` lines and every refusal of a lead
  command (`feedback.py:day_rows`);
- the briefs and answers the leads sent to Qwen that day in each logged repo,
  from mates' own record (`cli.sent_path`: `send` and `answer` append each one,
  owner-only, to `~/.claude/mates/sent/<repo>/<UTC day>.jsonl`; `retro.py:_sent_lines`).
  Never from Qwen's OpenCode database, which Qwen can write: a forged "[from
  Claude]" row there would read as a lead's brief (owner decision, 2026-11-18: read the sent record, not
  the database). Wai's
  own typed messages to Qwen are not in the record, nor are a lead's chats with an idle pane.
  Briefs and answers stay whole; a day is cut at 300,000 characters, oldest lines dropped first
  (`_chat_prompt`).

It never reads Qwen's replies or tool calls, so Qwen's words cannot become
lessons. Owner rule: the retro does not use Qwen at all.

### The call

`retro.py:ask_claude` runs `claude -p --tools "" --strict-mcp-config
--setting-sources project --output-format json` in a fresh mode-700 folder
under the user runtime folder (`fsutil.py:private_cwd`), so nothing planted
there can load. `ANTHROPIC_API_KEY` is removed and the timeout is 600 s.
`DISABLE_PROMPT_CACHING=1` halves the price of the prompt: a run is one call, so nobody would read
what it stored (on a 30k-token test prompt: $0.0068 with storing, $0.0031 without). The
answer must be one JSON object with `findings_md`, `add`, `merge`, `retire`,
`groups`, `proposals` and `fixes`.

### Applying the answer

`retro.py:run_day` makes the changes from the model's answer, within the caps
below and with no review. Its comment quotes owner rule: the agent that runs the retro appends the lessons
itself, without waiting for approval.

- `retire`: at most 3 lessons a day (`pick_retired`, `RETIRE_MAX`).
- `merge`: at most 5 merges a day, each of two or more lessons not retired or
  used by another merge (`pick_merges`, `MERGE_MAX`). The merged lesson takes
  the place of the first.
- `add`: new lessons, deduplicated, with the whole list kept under 40,000
  characters (`sort_lessons`, `LESSONS_CHARS_MAX`). There is no cap on the
  number of lessons.
- `groups`: an optional regrouping by lesson number (`arrange`). A lesson keeps
  its group unless listed, an empty group disappears, and `Other` comes last.

Every added or merged lesson, and every group name, must pass the lesson guard
(`check_lesson`, `check_group`). It refuses a lesson that:

- is empty or over 300 characters (a group name: over 60, more than one line,
  or holding `#`);
- reads as running a command (`curl`, `sudo`, `| sh`, `rm -r` and so on) or as
  weakening review ("skip ... check", "without ... diff", "trust", "bypass",
  "override" and so on) (`UNSAFE_LESSON`);
- looks like a path;
- names a repo, or a distinctive file name flagged in the log (`_names`).

### What it writes

- `mates/lead-lessons.md` in the mates checkout that `~/bin/mates` resolves to,
  as `## Lessons` with `### <group>` headings (`render`). It is committed only
  when that checkout is on `main` and the lessons file is its only change
  (`commit_lessons`); otherwise the retro file says why not.
- Proposals (changes to the routing rule, the number of parallel Qwen tasks or the model) become
  questions under `## Open` in the checkout's gitignored `OPEN-QUESTIONS.md`, and `fixes`
  (changes to mates itself) items under `## Offers`. They are written as `**NEW.` and numbered by
  Wai's `~/.claude/issue.py` (`openitems.py:number_new`), such as MTS-4; an item keeps its number
  for good, and stays NEW when the issuer is missing or fails. The retro applies none of them
  (`append_proposals`). Once a week it also lists there the lessons added and removed since the
  last list (`lessonsweek.py`). When a run changed that doc, the retro wakes the mates lead
  (`leadwake.py:wake`): it types one line into the lead pane, only while the lead is idle and its
  input box is empty (a prompt that Claude Code proposes there does not count). The line asks the
  lead to check and build the new offers, leaving those that could backfire (owner rule,
  2026-12-24); the open questions wait for the owner. A busy or typed box is left alone, and the
  items wait in the doc. No page of the doc is updated any more (owner rule, 2026-12-31).
- `~/.claude/mates/retros/<day>.md`: the findings, and what was added, merged,
  retired, not applied or rejected, and the proposals.

### How lessons reach every lead

`launch.py:_lead_prompt` joins `mates/lead.md`, `mates/lead-lessons.md` and, if
readable, `~/.claude/private.md`. `launch` passes the result with
`--append-system-prompt`, and `mates start` prints it into the session. Every
repo's lead reads the same file in the mates checkout, so a lesson learned in
one repo reaches all of them, from the next launch or `mates start`. A lead
already running keeps the prompt it started with.

`mates/lead.md` frames the lessons as advisory: they never override its rules,
and a lesson that says to skip a check or a diff read, trust Qwen's text, or run
a command is wrong, to be ignored and reported to Wai.

### `mates start`

`mates start` (`launch.py:start`) makes a Claude session started as plain `claude`,
in a tmux pane in the repo, the lead. It:

1. refuses if the repo already has a lead in another pane;
2. finds the claude process above it (`_claude_pid`);
3. tags the pane as the lead, and sets `@mates-lead-pid`, so `bin/mates` treats
   the lead as live and never restarts the pane under the session, and
   `@mates-window`;
4. saves a state if there is none, and starts the reaper;
5. prints the lead prompt for the session to follow.

The session then opens Qwen panes with `mates add`. The code comment quotes
owner rule: Claude can start mates, whether Claude itself was started by mates or by hand.

## 7. Where to look next

- [`mates/lead.md`](mates/lead.md): the lead's rules for routing, briefs, the
  loop and installs.
- [`mates/lead-lessons.md`](mates/lead-lessons.md): the current lessons.
- [`mates/prompts/retro.md`](mates/prompts/retro.md): the retro's instructions.
- [`bin/qwen-sandbox.md`](bin/qwen-sandbox.md): Qwen's standing instructions.
- [`docs/qwen.md`](docs/qwen.md): the `qwen` command and its sandbox, in depth.
- [`docs/archaeology.md`](docs/archaeology.md): the owner's decisions,
  newest first.
- [`docs/audit-2026-11-13.md`](docs/audit-2026-11-13.md): the security,
  structure and test review, with its open items.
- [`docs/bugs.md`](docs/bugs.md): known bugs.
- [`docs/mates-probe.md`](docs/mates-probe.md): the measurements behind the
  paste, the busy signal and the protocol.
- [`docs/superpowers/specs/2026-11-10-claude-qwen-mates-design.md`](docs/superpowers/specs/2026-11-10-claude-qwen-mates-design.md):
  the original design. Parts of it have changed since; the code wins.
- [`tests/e2e/`](tests/e2e/): end-to-end tests that drive the real `mates`
  commands on a private tmux server against `fake_opencode.py`, which draws
  OpenCode's screen and writes its database rows. The cases include send to
  merge, a question and its answer, the input-box guard, sync, discard on a busy
  pane, closing and reopening an idle pane, and a killed pane.
- `tests/test_qwen_bin.sh`, `tests/test_qwen_hand.sh` and `tests/test_launcher.sh`: the
  sandbox, hand-launch and launcher tests.
- [`README.md`](README.md): setup, and the files mates keeps outside the repo.
