# Known mates bugs

Open bugs in `mates` (the lead/Qwen pane launcher), newest first. A bug that gets
fixed leaves this list; its fix commit says what changed.

## 2026-11-16, from the human-music lead

### wait said idle while two panes were mid-reply

**Fixed (2026-11-16):** without the spinner on screen, busy asks the database too. A
chat whose newest assistant message is unfinished, or is a step that ended in tool
calls (not on an Escape's abort error), reads busy, as long as the OpenCode now in
the pane wrote it (the pane's process started before the chat's last write) within
MID_REPLY_S (30 min then; 65 min since 2026-11-17). A killed pane's unfinished reply still reads idle (the spire
bug of 2026-11-12 that made the screen decide alone).

At about 23:40, `mates wait 1` and `mates wait 2` each printed `idle` while both
panes were mid-reply: the footer showed the spinner, tool calls kept landing, and
there was no done.md or question.md. Both read busy again soon after, so it did not
reproduce on demand. With the input box on screen and the paste grace
(PASTE_GRACE_S, 30 s) over, two screen reads 2 s apart that missed the spinner were
enough: nothing asked the database.

- **Not known:** why the reads missed a spinner the lead saw (a redraw gap between
  steps, a footer cut on a narrow pane, or another footer while OpenCode waits for
  the shared model slot).

## 2026-11-16, from the mates lead

### wait timed out on a finished task that OpenCode kept going

**Fixed (2026-11-16):** with done.md or question.md written, `mates wait` stops the
pane when every user message in the worktree's OpenCode chats since the file's mtime
is OpenCode's own (no text, or exactly its continue line), then reports the file as
usual, plus a `mates:` line saying it stopped the pane (or that the pane still runs).
A lead's or Wai's message after the file keeps the old behaviour: wait for the reply.

Qwen wrote `.mates/done.md` at 19:22. At 19:27 OpenCode compacted its context and,
as after every automatic compaction, sent itself two user messages: an empty one,
then "Continue if you have next steps, or stop and ask for clarification if you are
unsure how to proceed." Qwen kept working for three hours (two more compactions,
the same pair each time). `mates wait` reports done only once the pane stops being
busy, so it timed out after four hours with the work long done.

## 2026-11-17, from the tests batch

### test_qwen_bin.sh's two-callers race flaked once under load

"two qwen server calls at once start one ollama serve" and "both callers get the same
server" failed once in a `scripts/test` run started while ruff and shellcheck were also
running; six runs on their own and the next `scripts/test` passed. Likely the 1 s race
window under CPU load. Watch for a repeat before widening the window.

## 2026-11-13, from the 11-12 retro

### The audit log can't compare Qwen's cost with Claude's

- 8 Qwen rows logged `worker_tokens: 0` after 1,000-9,200 s of wall time
  (likely the OpenCode session id changed mid-task, e.g. after a pane restart,
  so the count read an empty session). **Fixed (31eebdc):** tokens and
  compactions are summed over every top-level session in the worktree.
- `answered_by` records the model the server has loaded when the line is
  logged, not necessarily the one that answered.
- `claude-self` rows carry no lead tokens, so a takeover's cost is invisible.
- Probe checks are logged inline (about 10K characters each); a file path plus
  its sha would do.

## 2026-11-13, from the human-music and spire leads

### OpenCode loops on "no user query found in messages"; wait says idle

Not seen since: checked 2026-11-30, Ollama's log (serve.log, from 11-12 on) has the error only on 11-13 03:47 (4 retries in 16 s). Watch only; revisit if it comes back.

spire pane 2 (task b46d4ea614f6) made seven normal tool calls from a 3,199-char
plain-text brief, then OpenCode looped "no user query found in messages
[retrying in 19s ...]". The error is Ollama's ("chat prompt error", serve.log
2026-11-13 03:47:20) while building the prompt; the prompt was about 47K of the
65K window and OpenCode's last write was an empty assistant message, so the
failing request may be OpenCode's compaction call. Not truncation: the log's one
"truncating input prompt" is from 11-12 21:10. Not `answer` versus `send`: the
brief reached OpenCode as an ordinary text part.

- **Wanted:** `mates wait` reports an error the screen shows ("retrying in",
  "error") as `error: <line>` instead of `idle`, so the lead acts at once.
- **To learn:** what request fails, by logging the request OpenCode sends on
  the next occurrence.

## 2026-11-12, from the mates lead

### discard leaves a working Qwen running on the reset worktree

**Fixed (2026-11-16):** discard presses Escape twice on a busy pane and waits up to
STOP_S (20 s) for two not-busy readings; if Qwen keeps replying it refuses and
changes nothing (restart the pane with `mates remove N`, then `mates add`).

**Second press fixed (2026-11-16):** on a real pane the second Escape, sent 0.3 s
after the first, did not take, and the footer the first leaves ("esc again to
interrupt") read as idle. Busy now reads that footer as busy, and the one stop
(`stop_pane`, used by discard and wait) presses again only once it shows (or after
STOP_ARM_S, 3 s).

`mates discard N` resets the worktree to the lead's HEAD but does not stop
OpenCode. A Qwen still in its turn goes on editing the reset tree from its old
context, and the next `send` reads the pane as busy. One Escape does not stop it:
OpenCode needs two presses (the first only arms the interrupt).

- **Wanted:** discard interrupts a busy pane first (two Escapes, then wait for
  the spinner to go) or refuses while it is busy.
- **Worse with `/new`:** `/new` on a busy pane opens a fresh chat but leaves the
  old one running out of sight. Here it kept working the discarded task for three
  hours, edited the reset worktree, and kept the pane reading busy (its writes
  are the newest in the database). Only restarting the pane stopped it. mates'
  own `send` pastes `/new` only on an idle pane, so it is safe; a lead's hand
  `/new` on a busy pane is not.

## 2026-11-12, from the 00:30 WSL crash

### Two Qwen panes in one repo race for OpenCode's database at restart

**Start race fixed (2026-11-13):** a launch starts a repo's panes PANE_STAGGER_S (5 s)
apart. The two notes below are still open.

After the 00:30 crash, spire's two Qwen panes restarted within a second of each
other (00:48:04). Pane 2 came up. Pane 1 printed `Error: database is locked`,
`qwen` exited 1, and mates marked the pane failed. Someone restarted it at
00:49:25 as a fresh `opencode` with no `-s`, so it lost its old session.
human-music's two panes started the same way a second apart and both came up.

- **Likely cause:** all of a repo's worktrees share one OpenCode state folder
  (`qwen opencode-dir`, so one `opencode.db`). The failing run never wrote its
  "creating instance" log line, so it died opening the database while pane 2
  was writing to it (init plus "project copy refresh", 05:48:05–07Z in that
  folder's `log/opencode.log`). Not confirmed: three racing
  `opencode session list` runs on a fresh DB (24 tries) and on a copy of
  spire's DB and WAL (18 tries) never hit the lock, so the TUI start path is
  the suspect.
- **Wanted:** a lock error at start should not fail the pane. Either mates
  starts one repo's panes one after another, or `qwen` retries a start that
  fails with "database is locked". And a restart should keep the session id.
- **Stale session id after the hand restart:** `mates list` still shows pane
  1's pre-restart session (`ses_e31c95d2cffeQX26zVlwDjYAMU`), so
  `mates send --continue 1` would go to the wrong session. The open task was
  re-sent to the new pane as attempt 2 and is running.

## 2026-11-11, from the YTM mates lead

### A pane with an open task comes back idle after a WSL restart

After the 11:36 WSL crash, the pane holding YTM's open task came back (pane %7
became %4) showing the old transcript and generating nothing. The reply in
flight died with the server. mates still listed the task as open, under a new
OpenCode session id, and has no resend or resume. With the input-box bug
blocking `answer`, the only way out was discard, `/new`, then send again.

- **Wanted:** on launch, find tasks whose pane has no reply running and no
  finished reply, and say so. Offer a logged resend (same family as the
  dirty-worktree re-brief below).

## 2026-11-11, from the spire mates lead

### No way to re-brief a pane with a dirty worktree

mates has no way to send a pane back its work or give it a new brief when its
worktree is dirty. `mates send` refuses a dirty worktree, and `mates answer`
hits the input-box bug above. A pane restarted to pick up a new runtime can only
be re-briefed by pasting into tmux by hand, and that paste never reaches the
task log.

- **Wanted:** a supported, logged way to paste into a pane whose worktree has
  work in progress (for example `mates send --continue`, or `answer` once the
  input-box bug is fixed).
