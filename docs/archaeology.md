# Mates decisions

The owner's decisions about mates, newest first: what was decided and why.

| When | Decision | Why |
|---|---|---|
| 2026-12-01 | A task pulled for a cause outside Qwen (CPU load, a restart) is logged `withdrawn`, not failed; every Qwen row records its base commit and whether the lead's branch moved since. | Outside causes and the lead's own commits were counting against Qwen |
| 2026-11-30 | Runtime builds may reach the Go module proxy, its checksum database, and Google Cloud Storage, where the proxy sends every download. | Go repos had no way to give Qwen checkable work; the build sandbox runs only committed recipes and holds no personal data, and it already reaches open registries |
| 2026-11-30 | Qwen's context cache dropped from 8-bit to 4-bit, and its context grew from 64K to 96K (128K was tested too). | 43% of Qwen tasks ran out of context; recall held 12/12 in every test; 96K was no slower, while 128K pushed 2 more layers onto the CPU and generated 15-33% slower | 43% of Qwen tasks ran out of context; the cache is small for this model, so 4-bit doubles the room in the same memory |
| 2026-11-30 | The RAM stays at DDR4-2133; the RAM test passed, so no sticks are pulled. | 7 days with no kernel panic (the last was 11-23 00:54, the boot before the change); the restarts on 11-29 were the owner's own |
| 2026-11-29 | No Qwen starts while CPU pressure is above 10%: a launch opens the lead pane alone with no model warm-up, and opening a Qwen pane by hand is refused unless overridden. Sending and answering were already refused under load. | A loaded model on a busy machine made the desktop lag |
| 2026-11-27 | Qwen panes with no task close after 10 minutes unused, not 30. | To save resources: a closed pane frees its OpenCode process and the GPU lock, and the model stays loaded, so reopening is quick |
| 2026-11-27 | Qwen takes the RTX 5070 Ti from Charlie (hosaka's quality voice) only. It never stops hosaka-server: while Qwen runs, hosaka serves nicole on the GTX 1660 and refuses homo. | The old GPU lock kept nicole down whenever any Qwen pane was open, and nicole fits beside Qwen (tested: 0.5 s per line, the 1660 at 4.1 of 6.1 GB) |
| 2026-11-27 | The hosaka repo's failed Qwen pane is not reopened by hand. | Dropped by the owner |
| 2026-11-27 | Every repo gets a mates setup (a Claude lead with Qwen panes), hosaka included. | Qwen work was going only to the mates repo; the GPU sharing that hosaka needs was decided separately |
| 2026-11-27 | A reboot brings mates leads back as mates leads: the tmux restore marks them when it saves and relaunches them with `mates` instead of a plain `claude --resume`. | Since 11-24 no session outside this repo had sent Qwen any work, because each came back from the reboot without mates |
| 2026-11-24 | Phone notifications run on the owner's own ntfy server, in a separate private repo (`notify`) that any project can use. | Notifications serve many projects, so their code and config do not belong in mates |
| 2026-11-23 | The RAM was slowed to DDR4-2133 for a 48-hour test; a crash after that means pulling one pair of sticks. | One memory bit (bit 42) kept flipping and crashing WSL and Windows at 3200 |
| 2026-11-18 | The repo went public with its commit email as it is. | The same address is already on the owner's other public repos, so changing it here hides nothing |
| 2026-11-18 | The repo went public with its mentions of the owner's other projects and machine layout kept. | They are names and layout, not data or secrets |
| 2026-11-18 | When the owner's own hand-launched Qwen and a follower's both want the one model slot, the follower's running reply is stopped and requeued, and hers runs at once. Her Qwen goes through the same relay so mates can see its requests. | Her own work comes first |
| 2026-11-18 | Run by hand, `qwen` mounts only a git repo under `~/src`; a folder there with no repo of its own is refused. | Edits outside a repo would have no history to show or undo them |
| 2026-11-18 | Run by hand, `qwen` mounts only a project under `~/src`; anywhere else, including `~/src` itself and the home folder, it refuses. | The home folder is itself a git repo, so a folder with no repo of its own resolved to the whole home |
| 2026-11-18 | The retro reads mates' own private copy of each brief and answer, not Qwen's chat database. | Qwen can write its own database and could forge a brief there |
| 2026-11-18 | No Claude followers on day 1 of the week; Qwen is never limited by the followers switch. | Day 1 stays free for the owner's own work, and Qwen costs nothing against the weekly limit |
| 2026-11-17 | In the last 3 hours before the weekly reset, followers pace toward full use: real work in parallel, models chosen by quality and speed rather than price, and no make-work. | Unused allowance is lost at the reset, but burning it on nothing helps no one |
| 2026-11-17 | Followers off means only that no new subagents start. The lead keeps working: Qwen gets what it can do, the lead does the rest, and nothing waits for the reset. | Leads had read "followers off" as "stop working" |
| 2026-11-17 | While followers are on, the lead runs independent work in parallel followers. | Spare weekly allowance should become throughput |
| 2026-11-16 | Followers are off while the rolling 5-hour window is more than 75% used. | To keep room in the 5-hour window for the owner's own work |
| 2026-11-16 | Claude followers (the lead's own subagents, for hard problems or more throughput) may run while more than one day's share of the week's allowance remains under the pace cap; missing or stale usage data means off. | Stronger agents are worth it when the allowance can carry them |
| 2026-11-16 | Claude follower panes were dropped before being built; work goes to Qwen or the lead does it. | Not worth building at the time |
| 2026-11-16 | Claude followers run on the owner's Claude subscription, like the leads, never an API key; cost means how fast the usage limit fills. | One account and one limit to watch |
| 2026-11-13 | Claude alone writes the retro's lessons, from the log and the messages sent to Qwen, never from Qwen's replies; the lessons apply without the owner's sign-off. | Qwen's text must not steer the rules every lead loads |
| 2026-11-13 | At most 3 Qwen tasks run at once across all repos; a send past that is refused and names the busy panes. | One model slot: with 5 panes each reply waited about 7.5 minutes and 30% of requests re-read their whole prompt |
| 2026-11-13 | Qwen keeps its 64K-token context; leads size tasks to fit, and mates counts compactions per task for a week before any change. | The bigger contexts on offer cost speed, and the size of the compaction problem was not yet measured |
| 2026-11-12 | First RAM change to try: keep all four sticks at DDR4-2666 with Gear Down Mode on, nothing else changed, tested for 2 days under normal load. | Three kernel panics flipped the same bit, with four mixed sticks running above the CPU's four-stick rating |
| 2026-11-12 | A Qwen pane with no task, an idle screen and an empty input box closes after 30 minutes unused; its worktree stays and `mates add` reopens it. | Idle panes held memory and the GPU lock for nothing |
| 2026-11-12 | OpenCode's large logo is hidden, leaving just the input box. | OpenCode cannot start straight into a chat, so the logo was the part that could go |
| 2026-11-12 | Qwen's grep and glob tools are on whenever the host has ripgrep installed. | They had failed offline, trying to download a search program |
| 2026-11-12 | WSL memory stays at 32 GB. | The owner's choice after another session had lowered it from 40 GB |
| 2026-11-12 | WSL crash dumps were deleted and capped at 2; the old pilot folder was emptied; the RAM-timing reader was left, since it cannot run from WSL. | Disk space, and no use for the old files |
| 2026-11-12 | After `mates add`, Qwen panes get equal widths, and the Qwen area may grow to 2/3 of the window when they would be under 40 columns. | A 14-column pane was too narrow for OpenCode to draw, and sends to it kept failing |
| 2026-11-12 | The runtime build may download Playwright's browsers from its two official hosts. | A lead had copied browsers into a runtime by hand, outside the sandbox and the log |
| 2026-11-12 | Against the kernel panics, WSL was updated first; no GPU-memory cuts and no memory test at that point. | The update was the cheapest step; the evidence already pointed at RAM rather than the GPU driver |
| 2026-11-11 | The merged `mates-phase1` worktree was removed, its plan files kept in the local archive. | Nothing used it |
| 2026-11-11 | WSL's automatic memory reclaim is off, old crash dumps were deleted, and OpenCode waits up to an hour for a reply to start. | Reclaim was a suspect in the first kernel panic, the dumps filled C:, and requests queued behind another pane were being dropped at 5 minutes |
| 2026-11-11 | Each repo commits its test-tool recipe as `.mates/runtime.sh`; the lead builds it with `mates runtime` in its own sandbox, which sees only the script and its lockfiles, reaches only PyPI and npm, and never sees personal data; a request from Qwen for a tool is treated as a claim to check. | Qwen's sandbox had no test tools, and the sandbox must never hold personal data or install whatever Qwen asks for |
| 2026-11-11 | The finished mates work, hosaka's GPU-lock change and the dotfiles changes were pushed. | Finished work ships |
