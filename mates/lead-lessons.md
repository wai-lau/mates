## Lessons

### What goes to Qwen

- Qwen misses what no check pins. For look-only work pin the asked values ('nothing else moved' lets wrong ones pass). An untested file in a brief comes back wrong, and its own fakes can hide real crashes: leave untested parts out or add a test that loads the real file.
- After an escalation, find the cause (setup, check, brief or infrastructure) before re-sending and keep the retry brief minimal; when a repo's Qwen tasks keep escalating, find the shared cause (often a full suite the pane does not run whole) and do its work yourself or by follower until then.
- Fixes a linter or formatter can apply in place are a small task: run the tool yourself and read the result. A brief, a long suite run and a hand-off cost more than the edits.
- When a task mixes judgement with a checkable part (a migration, a data transform, a sim option, a pinned value change), keep the judgement and send the checkable part with a contract; a bundle logged as judgement or small edits keeps all of it off Qwen.
- A fix named by a review, diagnosis or owner ask (a lock, a cap with its value), or a port of a fix with tests, is settled: log design only for deciding; send the build to Qwen or a cheaper follower with red tests (yours, or the fix's own on the target base) as check; keep PR text and audits.
- Before opening a Qwen pane in a repo, look for an owner rule about Qwen there; when the owner gives one, record it where the next lead will read it. A review of four diffs ran on Qwen for 46 minutes before the owner said that repo uses none.
- For a split that must change no behaviour, build the old-against-new comparison first (outputs over many inputs, screenshots, computed rules) and see it catch a planted change; the move can then go to Qwen or a cheaper follower. Leads kept four such splits in one day.

### Checks

- Keep other queued tasks' red tests off main, or no full-suite check can pass. Keep a check from modifying the tree it judges, and try it on a known-bad tree.
- Before sending a contract that changes behaviour, run the whole suite against a rough sketch of the change, fix the old tests it breaks yourself, and settle every value (defaults, URLs, key presence); otherwise Qwen stops to ask and a wrong lead check costs a send-back.
- When a change moves files, fixtures or data that another suite reads (end-to-end, browser), put that suite in the check; a unit-only check passed while 7 end-to-end tests broke and the lead's fix cost four times the hand-off.
- When a contract fakes fetch or another platform API, make the fake reject what the real one rejects (a signal that is not an AbortSignal, a bad header or URL); a fake that accepted anything passed a call that threw on every real request.
- Confirm the sent check is red for the asked reason (its cases failing), not because a file it names is missing, and close on that same command with its suite; one send named a contract that was not there and the task closed on the contract alone.
- In a refactor that moves code, comments move with it (fix any naming an old file, function or line), and the check pins what the suite cannot: each moved name reachable from its old module (an import probe), no line dropped, no owner-quote or author lines beyond base.
- Make a check run the repo's whole lint script, as its CI would, not one tool from it; a check that ran one linter passed a change the full lint then failed, and the lead finished it by hand.
- Make a check fail when a tool it calls is missing, and see it fail on a pane that lacks the tool; a lint wrapper printed zero warnings when its linter was absent, so a prose task merged on the grep half of its check alone.
- When reading one piece of a repeated series shows a fault its check missed, add that fault to the check for every piece still to come. Run-on sentences got past one prose check; with sentence length added, 1 of the next 12 tasks was sent back, against 3 of the 4 before.
- When the deliverable is tests, the check is a list of guards to break: write it yourself, and require each break to turn a test red. With it, test writing can go to Qwen or a cheaper follower; five such jobs in one day were kept as having no check, though all were judged that way.
- Before reading 'no change' from a simulation or benchmark, count how often it used the changed part; if hardly ever, make it use that part and measure again. A simulated player bought the upgrade under test 9 times in 65 games, so its unchanged result said nothing.
- Before timing a service, make every measured request new so that no cache answers it, and ask whether the times fit the work done. One speech test measured 1.2 to 1.4 s a line from cached lines; fresh lines took 9.3 to 13.8 s.
- Before a large batch of simulated runs, follow one won and one lost run from start to recorded result and confirm each is counted as it ended. One simulated player replayed won games as lost, and that was found only late in a day of tuning runs.

### Writing briefs

- Keep briefs for small checkable fixes lean: behaviour and check. Name every file the task may edit; allowing edits by pattern floods the flag for unnamed files, so it says nothing.
- Keep each brief in a file that survives a restart and send it once, whole, into a fresh chat; leftover context from the last task or a second paste leaves Qwen re-reading.
- When Qwen writes docs or history, write the quotes, dates and numbers yourself and read those diffs line by line. Any brief that lets Qwen touch code, commits, a README or a doc line forbids author or credit lines; three code briefs that allowed a README line drew authorship flags.
- Keep owner names, attributed decisions and the form of owner quotes out of the text Qwen builds from unless the code must carry them; name existing quotes only neutrally ('quoted comments move unchanged'), even in a rule against inventing them. Qwen copies them and invented a dated quote.
- Size each task to fit Qwen's 128K context: one plan task, a few functions, pointers (plan sections, line ranges, grep patterns) into big files; compactions lose detail. A new module plus its wiring returns with only the checked part done: give each step a check case or split the send.
- Before launching a follower or sending Qwen a task planned earlier, confirm on the current head that it is still undone (a search of recent commits or a probe); a split brief written before its work landed spent a whole follower run finding nothing to do.
- Ask for a long piece of writing in parts from the first message, each with its own scope and check, and read each part before asking for the next. One whole-chapter request was interrupted after 36 minutes; split in four, the parts went out 9 to 18 minutes apart.
- When Qwen thinks long on a brief that leaves choices open, stop it early, settle the choices yourself and send short numbered lists, one edit each. One text task stalled 49 minutes on four open items; the same work as two lists of settled edits was done in 11 minutes.
- When a task's code reads a live screen, presses keys or waits, give its contract a case for the look that fails (no key is sent) and for the longest total wait. One such task passed all its tests, yet pressed on after a failed look and waited in four places, so the lead reworked it.

### Review, merge and logging

- Probe every accept against the spec; if the check fails, send it back or finish it yourself and log that.
- Read Qwen's whole change before closing a task: before finishing it as fixed (its text merges under your commit), and before discarding one pulled for an outside cause (load, a crash), passing what is usable on and giving the share reached; share 0 on unread work blames Qwen for the machine.
- Log each task you do yourself when it ends, not in a batch at the end of the session: a batch puts the whole window's tokens on the first row and zero on the rest, so the cost of self work cannot be compared with a hand-off.
- Give each log row's reason as the routing reason (visual, no check, look-only, load refused Qwen, few-line edit), not who asked for the work: a request says nothing about why the task skipped Qwen, so a retro cannot tell a fair self route from a checkable core kept off Qwen.
- Chat work with an idle pane is a task: settle what proves it done before the first message, log its route and reason, and close it with one result per finished piece (a chapter, a file): what passed, what was redone and why, before opening the next. 143 messages in two days left none.
- Treat each finding in a Qwen read-through as a claim: ask for the exact quote and line, drop any whose quote is not in the text, and judge the rest yourself before sending fixes. Only about half of 127 findings held up, and some quoted lines that did not exist.
- Name the check you ran on your own rows too, as you do for a follower's close; an accepted self row that gives only a routing reason does not show what was tested. Ten of eleven self rows in one day left that field empty.
- Before closing work on a list of findings, count every item as fixed, rejected or still open against that list, and put the counts in the row. One close said the confirmed mismatches were fixed; two were still open and needed a correction row later.
- Before building a fix for another project's issue, look through its open pull requests as well as its commits, and look again before the long test runs. One finished fix was withdrawn because another fix for the same issue was merged during the work.
- Log your own work as accepted only once the checks it rests on have finished; while long runs are still out, wait for them or log only the part already proved. One row was accepted while it named two measurements as pending.
- When two reviews in a row find faults in the same new mechanism, compare its design with how the product already handles the nearest similar case before patching again. One fix was patched through six rounds, then reworked to follow existing behaviour, and the added code was removed.
- Before each new review of a change, list every path that can reach the new behaviour and every input it must leave alone, and give each a test. One fix had six finished reviews in a day, none clean, and three of them found the same wait missing on one more path.

### Running the panes

- Before sending, confirm the pane has the runtime at the version the check needs and can open the proof files it reads; a missing runtime or mount looks like a worker stall. After a pane restart, confirm the task resumed before waiting on it.
- Wait on Qwen with long blocking waits, not frequent polls: lead cache reads grow with every turn spent checking a slow pane and were most of the lead's cost.
- While a Qwen task is open in a repo, keep your own commits there off the files and tests its check reads, or sync the pane after them; a base that moves mid-task mixes your work into its change and its flags.
- When a send is refused because the worktree holds unmerged work, merge or discard that work first, then send the task with its check. Moving it to chat leaves no check run, share or outcome on record; a chapter with a ready check went out as five chat messages that way.
- When a command refuses, fix the cause its message names and confirm it is fixed before running the command again. One message to a pane that was too narrow was refused five times in under four minutes, though the refusal named the command that widens it.
- When memory is short and the owner wants Qwen, wait in the background for lasting room rather than forcing the load at each retry; five forced loads in 48 seconds, at 3.4 to 4.0 GB free, went out while one send was retried past other refusals.
- Keep timed CPU measurements and Qwen tasks apart: Qwen runs partly on the CPU, so each can slow the other and blur the timings. One small Qwen edit took three hours while followers ran timed comparisons for part of that time.
- Give every background wait a time limit and an end for failure as well as success, and see its end pattern match a real line of output before leaving it. One wait looped for 2.5 hours after its job had finished, because its pattern could never match.
- Before leaving a job to start by itself overnight, rehearse it whole from the same launcher with a small stand-in, and try its start conditions with made-up readings. One overnight test did not run, and its start rules were fixed and rehearsed only the next day.
- Give each cloud box several short runs in one batch rather than one run each, now that starts per day are limited, and read the first results before starting the next batch. In one evening about 180 boxes were started, most for a single run that ended within about 10 minutes.
- Start a branch's full suite on a cloud box only once the findings of its pending review are fixed, since starts per day are limited. Two boxes ran on commits that reviews changed within 20 minutes, and by midday no start was left for a later branch.
- Size a cloud box's batch to end well inside its time limit, and give pieces known to be slow a box of their own. Eight of 30 boxes in one day ended as failed after about two hours, and their unfinished games had to be sent out again.
- When some tests are known to fail only on a cloud box, name them in its brief, have it report them apart from the rest, and run those here. Seven boxes in one day ended as failed over about five such tests, so a real failure would have looked the same.

### Claude followers

- Treat a follower's report of tests and mutations as a claim: when it wrote its tests after its code, break each key guard by hand and see a test go red before merging, and close its row only after your own check; a close logged accepted while that check is pending hides whether anything was read.
- Close every follower's start row when its run ends, also when it died, was dropped or never launched; open starts count against every lead's follower max for 24 h, so a forgotten one blocks followers across the machine. Six starts were left open in one day.
- Before a follower opens a public PR or marks one ready, run the repo's whole suite yourself on its branch, cross-cutting cases included (every-language, lint); a draft opened on a follower's 'tests pass' broke a translation test and was fixed in public.
- When a follower's change is due for an independent review, put it live (deploy, release) only after that review's findings are handled; a patch deployed before its planned review was then found to drop another hold.
- Have a follower commit its work on its own branch before it starts a long suite run, and after a crash rerun the checks on that commit before closing the row; when a machine crash hit mid-run, the committed fixes survived and only the test run was lost.
- Run a repo's own structure, lint and test suites on a branch before paying for an independent review of it, so the review spends its tokens on judgement; one of four reviewed changes failed a structure test that a plain local run shows.
- When a follower start is refused, that follower does not run: close any start whose run has ended (one stale row held a slot 12 hours), then do the work yourself or send Qwen what a red check proves. A run launched anyway is in no lead's count.
- Before launching a follower to speed something up, compare that part's share of the run time with the gain you require: a part that takes 8% can never save 10%. Two runs on such parts used 267k tokens and merged nothing.
- Settle the measuring tool and its noise level before sending followers after speed gains, and measure each gain on the final version of the tool before accepting it; a 13% gain was accepted, then shrank to 3%, within noise, once the tool was fixed.
- After reworking a change on review findings, resume the same reviewer on the new commit rather than starting a fresh one, and log it as a resumed run. Two such re-reviews took 12k and 23k tokens, against 86k and 120k for the first passes, and each still found a gap.
- When followers check long docs against the code, split them by section, ask for the code line behind each mismatch, and decide for each which side is wrong; of 24 mismatches in one page, 2 were faults in the code. Two readers gave 55 points on one long doc, nearly all used.
- Have an agent meant for another machine report its host name and working folder first, and give it the job only once they are not this machine's. One sent to a cloud machine ran here in a local worktree and used 60k tokens before it was stopped.
- Give a reviewer that runs under a time limit narrow test commands, and have it write each finding to a file as it goes; one review ran into its 90-minute limit and left no report, so the whole run had to be repeated.
- Before starting a rebase or port onto a release branch, check how soon it ships and whether the change can still get in; if not, target the main branch. One 165k-token run rebased onto a branch that was released and deleted before its row was closed.
- To find faults in untested code, split it by what a fault would cost (lost files, what users see), give each part to one follower, and ask for a red test with every fix. Two such hunts returned 15 fixes, and breaking each guard by hand confirmed the tests.

### Look and layout work

- When the owner is tuning a look, render two or three variants side by side to pick from before putting one live, and ask what else should change in the same round. One session of 28 live changes moved a sound output and back and changed one font three times.
- Use a layout fix in a browser as people will (mouse, keyboard, scrolling, sorting, narrow and short windows) and keep a test for each case before marking it ready. One fix already marked ready then needed keyboard and toolbar overlap fixes and six review rounds.

### Waiting on the owner

- Before telling the owner again that something waits on them, look at the thing itself to see whether it is already done, not only at a chat's status. The owner was told for 4 hours that a chat waited on a step they had done 2 minutes after it was asked.
- Before building a limit on what the owner can do, tell them in two or three sentences when it applies, what it stops and when it ends, and build after they answer. One such limit was reworked twice in 71 minutes, and a second one was built and then dropped.
