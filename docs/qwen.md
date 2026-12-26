# `qwen`: the local coding model, sandboxed

`qwen` runs a coding agent on the local model, in the git repo you are in,
inside a bubblewrap sandbox. Source: `bin/qwen` and the `bin/qwen-*` files beside it;
`qwen --help` prints the rules.

There are two kinds of launch, and the sandbox differs between them:

| | Run by hand | A `mates` pane or check |
|---|---|---|
| Where Qwen works | a worktree of its own, `.claude/worktrees/mates-qwen-0`; your checkout is not mounted | the pane's worktree; a check runs on a copy of it |
| Web | HTTPS to public addresses, through a proxy that logs each connection | none |
| Which repos | a git repo under `~/src` | the lead's repo |
| Model slot | goes ahead of the panes | waits its turn |

Work done by hand reaches your checkout when the repo's lead merges it as entry 0 (`mates check 0`,
`mates diff 0`, `mates merge 0`). Until then the next `qwen` carries on in the same worktree.

```
qwen                 # OpenCode
qwen exec -- <cmd>   # run <cmd> in the sandbox, return its exit code (no server, no model)
qwen server          # start or find the private Ollama server, print its address
qwen host            # print the running server's address, or exit 1 (never starts one)
qwen warm            # start or find the server and load the model in the background
qwen stop            # stop it; Charlie back if homo was asked
qwen opencode-dir    # print this repo's OpenCode state folder
qwen sandbox-test    # show what the sandbox can and cannot reach
qwen shell           # a bash inside the sandbox (no agent), to look around
qwen serve           # OpenCode's server, sandboxed, on 127.0.0.1:4096 (--port N for another)
qwen attach          # the TUI attached to that server, so the web page and the TUI share a session
```

`qwen serve` asks for a password when `~/.config/qwen/serve.env` (mode 600) holds
`OPENCODE_SERVER_PASSWORD=...`.

`qwen exec` is what `mates check` uses to run a Qwen worktree's tests: the same
mounts as an agent run, but no Ollama server, no relay (not even the clipboard
one), and no GPU lock of its own, so a check never loads the GPU or touches hosaka.

aider is gone (Wai retired it, 2026-11-10); OpenCode is the only agent.
`~/.local/state/qwen/aider/` from earlier runs is left where it is.

Run by hand with no arguments, `qwen` resumes the repo's last OpenCode session
(`--continue`); `qwen -s <id>` opens a given one, and `/new` in the TUI starts fresh.

Environment overrides:

| Variable | Effect |
|---|---|
| `QWEN_MODEL` | model (default `qwen4-35b-a3b-heretic:iq4xs`) |
| `QWEN_CTX` | context length OpenCode is told (default 131072, the model's own `num_ctx`) |
| `QWEN_OPENCODE` | path to the OpenCode binary |
| `QWEN_MIN_RAM_MB` | a new server refuses to start under this much available RAM (default 12288) |
| `QWEN_MEM_MAX`, `QWEN_TASKS_MAX` | the sandbox's memory and process limits (default `16G` and 8192) |
| `QWEN_STOP_ANYWAY=1` | `qwen stop` stops the server even while a live qwen session uses it |
| `QWEN_GIT_RO=1` | the whole git folder and a worktree's `.git` file are read-only: `git status` and `git diff` work; add, commit, ref and object writes fail, and the worktree cannot be pointed at another git folder. mates panes and `mates check` always set it. Any value but empty or `0` turns it on |
| `QWEN_ROOT=<dir>` | the repo top to mount, instead of finding it from the current folder; the current folder must be inside it. mates sets it for every launch and check |
| `QWEN_RUNTIME=<dir>` | `<dir>` is mounted read-only at the same path; its `env` file's `KEY=VALUE` lines (same filter as `mates/runtime.py`) are set inside, and a `PATH=` line goes in front of the sandbox PATH. A folder holding your home, or a secret path, is refused |
| `QWEN_CHECK_DIR=<dir>` | `qwen exec` only: mounts `<dir>` alone, at `/work/check`, and no repo. `mates check` sets it |
| `QWEN_PROOFS=<dir>` | the lead's proof files, read-only at `/opt/proofs` (`$MATES_PROOFS` inside). mates sets it |
| `QWEN_BRIEF=<dir>` | the lead's brief for OpenCode's side panel, read-only at `/opt/mates-brief`. mates sets it for panes |

## What happens when you run it

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false},
  "themeCSS": ".edgeLabel rect {opacity: 1}"}}%%
flowchart TD
  A[qwen] --> W[by hand: make or reuse the worktree mates-qwen-0]
  W --> B{private Ollama running?}
  B -- yes: found via OLLAMA_HOST in its /proc environ --> D
  B -- no --> C[Charlie off if loaded, start ollama serve on its last port if free, else any]
  C --> D[digest ~/.claude/CLAUDE.md and repo CLAUDE.md if changed]
  D --> E[build a throwaway sandbox home: copy-in files + digests]
  E --> F[relay: unix socket to the Ollama port]
  F --> G[bwrap: worktree rw, no home, empty env, no network but the relays]
  G --> H[OpenCode, talking to 127.0.0.1:11434 inside]
```

## The sandbox

| Inside the sandbox | Result |
|---|---|
| the git repo it works in (by hand: its worktree) | read-write (it has to edit code) |
| the repo's git dir, if it lives elsewhere (submodule, worktree) | read-write (read-only with `QWEN_GIT_RO=1`) |
| `.git/hooks`, `.git/config` | read-only, so nothing written can run later outside |
| with `QWEN_GIT_RO=1` (panes, checks and hand launches): the whole git dir, a worktree's `.git` file | read-only |
| other repos' OpenCode sessions | not there: each repo has its own folder |
| your home folder (`~/.ssh`, `~/.claude`, other repos) | not there |
| the network, in panes and checks | none; a unix socket to Ollama is the only way out (`qwen exec` lacks that too) |
| the network, by hand | HTTPS (port 443) to public addresses, through a proxy that logs to `~/.local/state/qwen/web.log` |
| by hand: your machine's own services, the local network, Ollama's API | out of reach |
| by hand: files that look secret (`.env*`, keys, `.netrc`, ...) | read as empty, and passwords in git remote URLs are blanked |
| by hand: git-ignored paths | tool folders such as `node_modules` and the folders in `~/.config/qwen/keep` can be read; the rest is empty |
| the clipboard | write-only: `xclip` inside (what OpenCode copies with) hands the text over a socket to `pbcopy` outside; reading it is refused, so paste with the terminal (Ctrl+V). Not there in `qwen exec` |
| environment | empty plus basics (`HOME`, `PATH`, `TERM`, `LANG`) and the OpenCode settings; no tokens |
| `/usr`, the OpenCode binary | read-only |
| user | you (`wai`), so files it writes are yours |
| your terminal | kept attached, so resizing the pane resizes the agent; safe because this kernel blocks terminal keystroke injection (`dev.tty.legacy_tiocsti = 0`). If that setting is ever on, `qwen` detaches the terminal and warns |

**How the repo is found.** `qwen` never runs git on the host to find the
repo, because a `.git` file or git config that Qwen planted in a folder it can
write (such as `.mates/`, where `mates check` runs) would point git at the lead's
checkout or at your home. The top is `QWEN_ROOT`, or else the nearest folder
above with a `.git` (refused inside any `.mates` folder). It refuses when:
`.git` is a symlink; a `.git` file points anywhere but this checkout's own
worktree folder (whose `gitdir` file must point back) or a submodule git dir;
`core.worktree` anywhere names a folder other than the top; a git config uses
`include`; or the top or a git dir is `/`, your home or above it, or a secret path.

OpenCode never stops for an approval prompt: no prompt may wait on Wai. Edits
and shell are allowed. Everything OpenCode would otherwise ask about is denied:
paths outside the repo and `/tmp`, reading `.env` files, a repeated identical
call, its question tool and plan mode. The sandbox runs in a systemd user scope capped at 16 GB
of memory and 8,192 processes (`QWEN_MEM_MAX`, `QWEN_TASKS_MAX`), so a runaway process or a
fork bomb cannot take the machine. A refused call tells Qwen to ask instead (the lead, in
`.mates/question.md`, for a mates task). The sandbox is the guard; these rules
only keep Qwen from waiting on a human.

A mates pane has no web, and web fetch is off there. When Qwen needs a page or docs for a task it
asks in `.mates/question.md`, and the lead fetches and answers. Every URL goes past a reviewer, so
nothing in the repo can leak out through a request.

All panes share the private server's one slot, so a request can wait behind another pane's. Most
waits are short: over 7,283 model requests from 2026-12-12 to 12-26, half took under 11 seconds and
nine in ten under 61, but the longest took 35 minutes. OpenCode waits up to an hour for a reply to
start (`headerTimeout`) and up to an hour between streamed chunks (`chunkTimeout`); its own
5-minute defaults dropped queued requests.

Limits worth knowing:
- **What it writes can run as you later.** Bad code planted in a test or script runs as
  you the first time you run it outside the sandbox. Review the diff before merging or running it.
- **It runs as you, not as a separate user.** A kernel-level escape from bwrap
  would land as `wai`. (mates panes run the same way: as `wai`, inside bwrap.)
- **Other repos are invisible,** even a parent repo (for example `exec-fn` when
  you work in its `spire` submodule).

## Giving it more files: `~/.config/qwen/copy-in`

At every launch, the files listed there are copied into the sandbox's
throwaway home. One per line:

```
~/.gitconfig
~/.config/git/ignore:.config/git/ignore     # <source>:<path inside the sandbox home>
```

Add a line when the agent needs a file from your home. Secret paths are
refused even if listed: `~/.ssh`, `~/.gnupg`, `~/.secrets`, `~/.claude`,
`~/.config/gh`, and files named `.env*`, `*.pem`, `*.key`, `.credentials*`.

## Standing instructions: CLAUDE.md digests

The full CLAUDE.md files are long and mostly about Claude's own tools, so
`qwen` gives the model short digests instead (at most 150 words each):

- one of `~/.claude/CLAUDE.md`, keeping only rules that apply to every repo;
- one of the repo's `CLAUDE.md`: commands, conventions, hard code rules.

Claude writes each digest with one small `claude -p` call the first time a
CLAUDE.md is seen or after it changes. The instructions it follows are in
`bin/qwen-digest-prompt.md`. Digests are cached in
`~/.config/qwen/digests/<hash>.md` and never written into the repo. To see
what the model gets: `cat ~/.config/qwen/digests/*.md`. If the Claude login has
lapsed, the digest is skipped with a warning and `qwen` runs without it.

## Where state lives

| Path | What |
|---|---|
| `~/.local/state/qwen/serve.log` | private Ollama server log |
| `~/.local/state/qwen/opencode/<repo key>/` | OpenCode sessions for one repo and its worktrees (persist between runs); `qwen opencode-dir` prints it |
| `~/.local/state/qwen/server.port` | the last server's port, reused when free so open panes' relays keep working |
| `~/.local/state/qwen/locks/<pid>` | one per OpenCode session, and one for the server; hosaka sees the 5070 Ti as Qwen's only while it has a model loaded |
| `~/.local/state/qwen/web.log` | the connections hand-launched sessions made |
| `~/.config/qwen/copy-in` | files copied in |
| `~/.config/qwen/keep` | git-ignored folders a hand-launched Qwen may read |
| `~/.config/qwen/hide` | paths covered by an empty folder or file in every session |
| `~/.config/qwen/digests/` | CLAUDE.md digests |

The key is the main checkout's path with every character outside
`[A-Za-z0-9]` turned into `-` (the rule `~/.claude/projects` uses). A shared git
folder not named `.git` (a submodule, a bare repo) is its own key.

`~/.local/state/qwen/` honours `XDG_STATE_HOME`.

**Old sessions are not migrated.** Before per-repo folders, every repo shared
`~/.local/state/qwen/opencode/opencode.db`. It is left where it is: moving its
sessions into one repo's folder could show them to the wrong repo. To keep one
repo's old sessions, copy that file into the folder `qwen opencode-dir` prints
for that repo (only if no other repo's sessions in it matter to you).

## Switching models

Try one for a session:

```
QWEN_MODEL=qwen3.8-27b-turbo-heretic:mtp-iq4xs QWEN_CTX=131072 qwen
```

The default is the `MODEL=` line near the top of `bin/qwen`. To add a new
model, see "Rebuilding a model" in `docs/models.md`.

## Known quirks

- **The first reply after a cold start is slow** while the model loads (29 GB)
  and reads the agent's system prompt.
- **The older 27B model may say it is Claude.** That merge was partly trained on Claude
  Opus outputs.
- **OpenCode works offline,** with update checks, model-catalog fetch, plugin
  and LSP downloads all turned off. If it ever errors about a missing provider
  package, it is trying to download one and the sandbox blocks it.
