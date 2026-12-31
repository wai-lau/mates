# Local LLM Learning

Running local LLMs on one Windows + WSL2 workstation: what runs, how to use it,
and what was tried. Updated 2026-12-26.

- Daily use of the local coding model: [`docs/qwen.md`](docs/qwen.md)
- Every model tried, with measurements: [`docs/models.md`](docs/models.md)
- `mates` (`bin/mates`): Claude Code as the lead in the left tmux pane, sandboxed
  Qwen (OpenCode) panes on the right, each in its own worktree; the lead sends,
  checks, diffs and merges their work. Spec:
  [`docs/superpowers/specs/2026-11-10-claude-qwen-mates-design.md`](docs/superpowers/specs/2026-11-10-claude-qwen-mates-design.md)
  (the two-pane revision)
- Started in `~/src`, the folder that holds the repos, `mates` opens one Claude that manages the
  chats running in them ([The Envoy](ARCHITECTURE.md#the-envoy))
- How mates works, its trust boundaries and a task's lifecycle: [`ARCHITECTURE.md`](ARCHITECTURE.md)
- Retired tools and finished plans: [`ARCHAEOLOGY.md`](ARCHAEOLOGY.md)
- The TTS server (hosaka): [`docs/superpowers/specs/2026-06-22-local-tts-server-design.md`](docs/superpowers/specs/2026-06-22-local-tts-server-design.md)

## Hardware

| Component | Spec |
|---|---|
| GPU 0 | NVIDIA RTX 5070 Ti, 16 GB (Blackwell, sm_120), about 13.5 GB free with the Windows desktop up |
| GPU 1 | NVIDIA GTX 1660, 6 GB (Turing, sm_75), about 5 GB free |
| WSL2 RAM | 35 GB |
| OS | Windows + WSL2, Ubuntu 24.04 |

About 18.5 GB is free on the two GPUs together, and `qwen` leaves 1.5 GB of it for the screens
and 4 GB on the GTX 1660 for voice and subtitles. The rest of a model goes to RAM, which makes it
slower (see `docs/models.md`); a mixture-of-experts model runs well with its experts there. A new
server refuses to start with under 12 GB of RAM available.

## Current setup

| Piece | What |
|---|---|
| Runtime | Ollama 0.40.22, system service on `127.0.0.1:11434` (settings in `/etc/systemd/system/ollama.service.d/override.conf`) |
| Coding model | `qwen4-35b-a3b-heretic:iq4xs`, 128K context (why: `docs/models.md`); the 27B turbo stays installed |
| Coding agent | OpenCode 1.19.5 (`~/.local/opt/opencode-1.19.5/`), run through `qwen` inside a bubblewrap sandbox |
| Old default | `gpt-oss:20b` (still installed: emet's extractor and hosaka use it, with `nomic-embed-text`) |
| Model definition | `ollama/qwen4-35b-a3b-heretic-iq4xs.Modelfile` (earlier: `ollama/qwen3.8-27b-turbo-heretic-mtp-iq4xs.Modelfile`) |

`qwen` runs its own private Ollama server on a free port (found again by
reading its process environment, never a fixed number); a restarted server
keeps its last port when that is free, so open Qwen panes keep working. The system service is
left alone. The 5070 Ti fits Qwen's model or Charlie (hosaka's quality voice), and the
most recently used stays loaded: a Qwen chat request drops Charlie (hosaka keeps serving
nicole on the GTX 1660), and `homo` unloads Qwen's model while its server and sessions stay
up. `qwen stop` brings Charlie back when homo was asked.

## Daily commands

```
qwen                 # OpenCode on the local model, sandboxed, in the current git repo
qwen exec -- <cmd>   # run a command in the sandbox (no server, no model), return its exit code
qwen shell           # a bash inside the sandbox, to look around
qwen server          # start or find the private server, print its address
qwen warm            # the same, and load the model in the background
qwen stop            # stop the private server (Charlie back if homo was asked)
qwen sandbox-test    # print what the sandbox can and cannot reach
qwen --help          # the full rules

mates                # Claude as the lead of the current repo; later runs restore its chat
mates chats          # every chat running in ~/src and what waits on you (add a name for one)
mates open <folder>  # start the chat of a folder in ~/src
mates autoclose on   # close a chat's tab after 2 idle hours (off, --hours N)
mates stay --until 14:30 "<why>"  # not this chat, until then
mates cloud          # heavy work on a cloud machine: how, how many are left, which were started
mates worktrees      # finished git worktrees in ~/src; --remove removes them (every night too)
```

Checks:

```
ollama ps                                         # system server: what is loaded
OLLAMA_HOST=$(qwen server) ollama ps              # private server: model, CPU/GPU split, context
/mnt/c/Windows/System32/nvidia-smi.exe            # memory per GPU
free -h                                           # WSL RAM
journalctl -u ollama -n 50                        # system server log
tail ~/.local/state/qwen/serve.log                # private server log
```

Use Windows' own `nvidia-smi.exe`: each run of the Linux one under WSL leaves objects behind in the
Windows GPU driver until Windows restarts, which adds up when something polls it.

## Ollama service config

`/etc/systemd/system/ollama.service.d/override.conf`:

```
[Service]
Environment="OLLAMA_KEEP_ALIVE=-1"
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_NUM_PARALLEL=2"
Environment="OLLAMA_CONTEXT_LENGTH=8192"
```

The private `qwen` server overrides the ones that matter for a coding agent:
one slot (`NUM_PARALLEL=1`), a 4-bit KV cache (`KV_CACHE_TYPE=q4_0`), spread
across both GPUs (`SCHED_SPREAD=1`) with room left on each
(`LLAMA_ARG_FIT_TARGET=1536,4096`, in MB), 60-minute keep-alive, and the context
from the model's Modelfile.

## What didn't work

- Default Q4 `qwen3.8:27b` from the Ollama library (17 GB): spills 5.3 GB
  to CPU even at 32K and generates at 2 tok/s. Replaced by smaller quants.
- unsloth GGUF chat templates with Claude Code: their Jinja template raises
  "System message must be at the beginning" on Claude Code's multi-part system
  prompt, so every request is HTTP 500. Fix: import the weights with Ollama's
  own `RENDERER qwen3.8` / `PARSER qwen3.5` (see `ollama/*.Modelfile`).
- Long Hugging Face repo names: Ollama rejects them ("invalid model name").
  Download the GGUF with `curl` and `ollama create` from the file.
- Two workers at once on one 27B model: 0.4-0.5 tok/s each. One at a time.
- Older attempts (gpt-oss era): the `gpt_oss.chat` reference
  implementation needs unpublished `triton_kernels`; Homebrew's llama.cpp is
  CPU-only (the official llama.cpp CUDA build works, in
  `~/.local/opt/llama.cpp-b12257/` until 2026-11-10, but Ollama's automatic MoE placement made it
  unnecessary).

## Tests

`scripts/test` runs everything: lint, the unit tests, the shell tests and the end-to-end tests. It
needs the repo's runtime, which `mates runtime` builds ([`docs/runtime.md`](docs/runtime.md)).
`scripts/lint` is the lint step alone.

## Git hooks

Turn them on once per clone:

```sh
git config core.hooksPath .githooks
```

- `pre-commit` runs `line-length-check` on the lines a commit adds. Long lines already in
  the tree pass until someone edits them; files it leaves alone are listed in `.line-length`.
- `pre-push` runs `public-leak-check`, which stops a push to a public remote when it carries
  owner quotes, logins or names from a private list. Hits that are meant to be public (the
  made-up quotes in the guard tests) are listed in `.leak-allow`.

Both tools come from the owner's dotfiles (`~/bin`). When one is not on `PATH`, its hook
prints a warning and lets the commit or push through.

## Files outside this repo

| Path | What |
|---|---|
| `~/bin/qwen` | symlink to `bin/qwen` here |
| `~/.config/qwen/copy-in` | files copied into the sandbox at each launch |
| `~/.config/qwen/hide` | paths Qwen never sees |
| `~/.config/qwen/digests/` | short digests of CLAUDE.md files, by hash |
| `~/bin/mates` | symlink to `bin/mates` here |
| `~/bin/claud` | symlink to `bin/claud` here (a Claude follower in a pane to the right) |
| `~/.local/state/qwen/` | server log, OpenCode sessions (one folder per repo), GPU locks, the server's last port |
| `~/.config/qwen/keep` | git-ignored folders a hand-launched Qwen may read (the rest look empty to it, but for tool folders such as `node_modules`) |
| `<repo>/.claude/worktrees/mates-qwen-0` | where a hand-launched Qwen works (it never writes your checkout); the repo's lead merges it as entry 0 |
| `~/.config/mates/runtime/<key>.sh` | runtime recipes for public repos, which keep `.mates/` out of git (`docs/runtime.md`) |
| `~/.local/opt/opencode-1.19.5/` | OpenCode binary |
| `~/.claude/mates/` | mates state per repo and the task log (local only) |
| `~/.local/state/mates/` | mates runtimes and check snapshots (only the owner, Wai, can write there) |
| `~/.config/mates/qwen-always` | repos whose lead may use Qwen at any time, also while Claude comes first |
| `~/.config/mates/qwen-never` | repos that use no Qwen, so that their log rows say so |
| `~/.config/mates/private` | folders whose chats `mates chats` lists by state only, without what they say |
| `~/.config/systemd/user/mates-retro.timer` | runs `mates retro` each night at 04:30 (units in `deploy/`) |

## Cleanup if abandoning

```
qwen stop
systemctl --user disable --now mates-retro.timer
ollama rm qwen4-35b-a3b-heretic:iq4xs qwen3.8-27b-turbo-heretic:mtp-iq4xs
rm -rf ~/.local/opt/opencode-* ~/.config/qwen ~/.config/mates
rm -rf ~/.local/state/qwen ~/.local/state/mates ~/.claude/mates
rm ~/bin/mates ~/bin/claud ~/bin/qwen
```
