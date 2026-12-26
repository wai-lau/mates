# Known mates bugs

Open bugs in `mates` (the lead/Qwen pane launcher), newest first. A bug that gets
fixed leaves this list; its fix commit says what changed. Last checked against the
code: 2026-12-26.

## 2026-11-17: test_qwen_bin.sh's two-callers race flaked once under load

"two qwen server calls at once start one ollama serve" and "both callers get the same
server" failed once in a `scripts/test` run started while ruff and shellcheck were also
running; six runs on their own and the next `scripts/test` passed. Likely the 1 s race
window under CPU load. Watch for a repeat before widening the window.

## 2026-11-13: `answered_by` names the loaded model, not the one that answered

The audit log's `answered_by` is the model the server has loaded when the row is written
(`tasklog.answered_by`), so it is empty after an unload and wrong after a switch.

## 2026-11-13: OpenCode loops on "no user query found in messages"; wait says idle

Not seen since: Ollama's log (`serve.log`, from 11-11 on) has the error only on
2026-11-13 at 03:47, 4 retries in 16 s. Watch only.

A pane made seven normal tool calls from a 3,199-character plain-text brief, then
OpenCode looped "no user query found in messages [retrying in 19s ...]". The error is
Ollama's ("chat prompt error"), raised while building the prompt. The prompt was about
47K of the 65K window and OpenCode's last write was an empty assistant message, so the
failing request may be OpenCode's compaction call.

- **Wanted:** `mates wait` reports an error the screen shows ("retrying in", "error") as
  `error: <line>` instead of `idle`, so the lead acts at once.
- **To learn:** which request fails, by logging the request OpenCode sends on the next
  occurrence.

## 2026-11-12: a locked OpenCode database fails a starting pane

All of a repo's worktrees share one OpenCode state folder, so one `opencode.db`. Two
panes that started within a second of each other raced for it: one printed `Error:
database is locked`, `qwen` exited 1, and mates marked the pane failed. A launch now
starts a repo's panes 5 s apart (`PANE_STAGGER_S`), which avoids the race it was seen
in. Nothing retries the start if the lock is hit another way.

- **Wanted:** `qwen` retries a start that fails with "database is locked".

## 2026-11-11: after a crash, nothing says an open task's reply died

The pane that holds an open task comes back after a WSL restart with its old transcript
and generates nothing, because the reply in flight died with the server. The task still
reads open and `mates wait` prints `idle`. The way on is `mates answer N --sendback`
with the brief restated whole.

- **Wanted:** a launch names the open tasks that have no reply running and no
  `done.md`.
