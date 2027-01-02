"""Warnings `mates log-route` prints about a row (and the fields they set): a follower close
with no check or no token count, a row logged right after another."""
import re
import sys

import reviewtokens


def _close_tokens(rec, tokens, why=None, start=None):
    """A follower's close always carries worker_tokens: the number, or "unmeasured" when none was
    given, or 0 for accepted work, which must have used some (the retros for 12-07 and 12-15). A
    follower that failed or was withdrawn may never have run, so its 0 stands. A review that ran
    as a process of its own is counted from its transcript (reviewtokens.py)."""
    zero = tokens == 0 and rec["outcome"].startswith("accepted")
    if (tokens is None or zero) and (found := reviewtokens.count(start or {}, rec)):
        rec["worker_tokens"], rec["worker_wall_s"] = found
        print(f"mates: {found[0]} worker tokens, read from the review's own transcript",
              file=sys.stderr)
        return
    if why and not (tokens is None or zero):
        print("mates: --tokens-why goes with a close that has no --worker-tokens; not logged",
              file=sys.stderr)
    if tokens is None or zero:
        rec["worker_tokens"] = "unmeasured"
        if why:  # a count missing for a reason, told apart from a forgotten one
            rec["tokens_why"] = why
            return
        print(f"mates: {'--worker-tokens 0' if zero else 'no --worker-tokens'} on this follower "
              'close, so it is logged "unmeasured"; take the number from the follower\'s '
              "completion notice (total tokens) and pass --worker-tokens N, or say why there is "
              "none "
              'with --tokens-why "<reason>"', file=sys.stderr)


FUTURE_CHECK = re.compile(
    r"\b(?:will (?:run|check|verify|test|confirm|review|read)|going to|yet to|still to"
    r"|plan(?:s|ned)? to|to be (?:run|checked|done|verified|tested|confirmed))\b", re.I)


def _warn_own_unchecked(a):
    """One line when an accepted row of the lead's own work names no check (10 of 11 on 2026-12-25).
    Look-only work has none to name."""
    if a.outcome == "accepted" and not a.checked and a.why != "look-only":
        print('mates: this row names no check; next time add --checked "<the check you ran>", or '
              '"none: <why nothing could be checked>"', file=sys.stderr)
    elif a.outcome == "accepted" and (hit := FUTURE_CHECK.search(a.checked or "")):
        print(f'mates: --checked says "{hit[0]}": a check still to come is not one you ran; log '
              "the row once it has", file=sys.stderr)


def _warn_unchecked(a):
    """One line when a follower close names no check the lead ran and is accepted or passes on a
    claim (one accepted that way turned out to have two blockers)."""
    if a.checked:
        if a.outcome == "accepted" and (hit := FUTURE_CHECK.search(a.checked)):
            print(f'mates: --checked says "{hit[0]}": a check still to come is not one you ran; '
                  "run it, then close the follower", file=sys.stderr)
        return
    if hit := re.search(r"\bclaim(?:s|ed)\b", a.summary, re.I):
        print(f'mates: this follower close says "{hit[0]}": a claim is not a check; '
              'name one you ran yourself with --checked "<the check you ran>"', file=sys.stderr)
    elif a.outcome == "accepted":
        print("mates: this accepted follower close names no check you ran; run one and name it "
              'with --checked "<the check you ran>"', file=sys.stderr)


def refuse_claude_first(a, root, mine, reasons):
    """`--why claude-first` on new work while Claude does not come first is refused, nothing
    logged: the retro cannot tell a fair route from a habit (3 follower starts on 2026-12-23, 4 rows
    on 2026-12-26, all past a warning). A close keeps its start's reason, and with no usage data
    nothing is known, so both pass. So does a row for work that is done when Claude came first at
    this repo's row before it (`mine`): the switch may have turned while the work ran."""
    import chat  # imported here: chat imports cli, which imports this through panes
    import cli
    import usage
    started = a.outcome == "started"
    if a.why != "claude-first" or (a.for_task and not started):
        return
    h = usage.read()
    if "why" in h or chat.claude_first(root, h):
        return
    if not started and mine and (mine[-1].get("followers") or {}).get("claude_first"):
        return
    cli.die("--why claude-first, but Claude does not come first here now (mates followers says "
            "when it does); nothing logged. Give the reason that fits: "
            f"{', '.join(r for r in reasons if r != 'claude-first')}")


DROPPED = re.compile(r"\b(?:dropped (?:on|before|after)|reverted (?:on|before|after|as)"
                     r"|withdrawn|abandoned|gave up|given up)\b", re.I)
PENDING = re.compile(r"(?<!\bno )(?<!\bnone )(?<!\bnothing )(?<!\b0 )\b(?:still )?pending\b",
                     re.I)
# "suites running", "box session_... running": not a game or a number that runs
AT_WORK = re.compile(r"\b(?:suites?|tests?|runs?|box(?:es)?(?: session_\w+)?|checks?|retakes?) "
                     r"(?:(?:is|are|still) )*(?:running|in progress)\b(?! number)", re.I)


def warn_unfinished(a, task_id):
    """One line when an accepted row says that its work was dropped or that a check is still out
    (on 2026-12-29 one of each was logged accepted), or that one still runs (7 on 2027-01-01)."""
    if a.outcome != "accepted" or a.route not in ("claude-self", "claude-subagent"):
        return
    said = f"{a.summary}\n{a.checked or ''}"
    fix = f'mates log-correct {task_id} "<what became of it>"'
    if hit := PENDING.search(said) or AT_WORK.search(said):
        print(f'mates: this accepted row says "{hit[0]}": log work once its checks have finished, '
              f"or only the part already proved. When the rest is in: {fix}", file=sys.stderr)
    if hit := DROPPED.search(said):
        print(f'mates: this accepted row says "{hit[0]}": work that never went live is '
              f"--outcome withdrawn. If that is this row: {fix}", file=sys.stderr)


def explain_owner_rule(a, root):
    """What `owner-rule` means, when it is chosen in a repo not marked as using no Qwen: the only
    row with it on 2026-12-29 was about the owner's yes to a test."""
    import cli
    if a.why == "owner-rule" and not cli.loadguard.qwen_never(root):
        print("mates: --why owner-rule says that the owner allows no Qwen for this work, and "
              "nothing else she decided. If she allows none in this whole repo, add its path to "
              f"{cli.loadguard.QWEN_NEVER}: every row then says so by itself, and --why gives the "
              "reason that fits the work", file=sys.stderr)


def warn_kept_from_followers(a, task_id, switch):
    """One line when the lead kept new work while Claude comes first and slots are free: that work
    is the followers' (five rows in the endgame of 2026-12-29, 98 or 99 slots free, no follower).
    Quiet when the reason already speaks of followers, and for look-only work."""
    if a.route != "claude-self" or a.for_task or a.why == "look-only" \
            or not (switch.get("claude_first") and switch.get("free")) \
            or re.search(r"\b(?:follower|subagent)s?\b", a.reason, re.I):
        return
    print("mates: Claude comes first now and follower slots are free, so work like this goes to "
          "Claude subagents. Say in the reason why no follower did this piece; for this row: "
          f'mates log-correct {task_id} "no follower: <why>"', file=sys.stderr)


WROTE_TESTS = re.compile(r"\b\d+ tests\b(?! (?:pass|fail|that))|\btests (?:for|from|written)\b",
                         re.I)


def warn_tests_kept(a, root, mine):
    """One line when the lead kept the writing of tests that Qwen could have had (four repos on
    2026-12-28, one because no red check could exist before the tests): the breaks nobody caught
    are that check. Quiet while Claude comes first and where the owner allows no Qwen."""
    import chat
    import cli
    import usage
    if a.for_task or a.why not in ("design", "no-check", "few-line") \
            or not WROTE_TESTS.search(a.summary) or cli.loadguard.qwen_never(root) \
            or any(r.get("why") == "owner-rule" for r in mine):
        return
    h = usage.read()
    if "why" not in h and not chat.claude_first(root, h):
        print("mates: for tests after a mutation run, choose the breaks that matter yourself; "
              "running those breaks again is a red check, so next time Qwen can write the tests",
              file=sys.stderr)


def _warn_back_to_back(lead_tokens):
    """A row under 30 s after the previous one; with no lead tokens of its own (0, or the cost
    fields empty), say that the previous row took the whole window."""
    if not lead_tokens:
        print("mates: this row comes under 30 s after the previous one and got 0 lead tokens: the "
              "previous row took the whole window. Log each task when it ends, not in a batch",
              file=sys.stderr)
        return
    print("mates: this row comes under 30 s after the previous one; log each task when it ends, "
          "not in a batch (the lead's tokens are measured since the previous row)", file=sys.stderr)
