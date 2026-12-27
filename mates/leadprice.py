"""The lead's price per token, for the "$X saved" line in Qwen's side panel (bin/qwen-tui/saved.js).

Owner rule, 2026-12-01: the rate is whatever model the leader is using. `stamp` writes the lead's
model and its prices to price.json beside a pane's brief (the folder bin/qwen mounts read-only at
/opt/mates-brief), so the panel prices Qwen's tokens at what the lead would have paid. The model is
the newest one in the lead's own transcript (CLAUDE_CODE_SESSION_ID). Best effort: an unknown model
or no transcript writes nothing, and the panel falls back to Claude Opus 5.5.
"""
import json
import math
import os
import re
import tempfile
from pathlib import Path

# $ per million tokens: (input, output, cache read). Anthropic's list prices, as of 2026-12-10.
PRICES = {
    "claude-opus-5-6": (4.0, 20.0, 0.20), "claude-sonnet-5-6": (2.0, 10.0, 0.10),
    "claude-fable-5-2": (8.0, 40.0, 0.20), "claude-mythos-5-2": (8.0, 40.0, 0.20),
    "claude-fable-5-1": (10.0, 50.0, 1.00), "claude-fable-5": (10.0, 50.0, 1.00),
    "claude-opus-5-5": (4.0, 20.0, 0.20), "claude-opus-5": (5.0, 25.0, 0.50),
    "claude-opus-4-8": (5.0, 25.0, 0.50), "claude-opus-4-7": (5.0, 25.0, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10), "claude-sonnet-5": (2.0, 10.0, 0.20),
    "claude-sonnet-4-6": (3.0, 15.0, 0.30), "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
CACHE_S = 3600  # how long a chat's conversation stays cached after its last reply


def lead_model(transcript):
    """The model of the newest assistant message in the lead's transcript, or None."""
    model = None
    try:
        with open(transcript, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"assistant"' not in line or '"model"' not in line:
                    continue
                try:
                    m = (json.loads(line).get("message") or {}).get("model")
                except ValueError:
                    continue
                if isinstance(m, str) and m.startswith("claude-"):
                    model = m
    except (OSError, TypeError):
        return None
    return model


def price_for(model):
    """{"model", "input", "output", "cache_read"} in $ per million tokens, or None for an unknown model.
    A dated or suffixed id (claude-opus-5-5-xyz, claude-opus-5-5[1m]) matches its family's entry."""
    for name in sorted(PRICES, key=len, reverse=True):
        if model == name or (model or "").startswith(name + "-") or (model or "").startswith(name + "["):
            i, o, c = PRICES[name]
            return {"model": name, "input": i, "output": o, "cache_read": c}
    return None


def line_cost(raw, seen, since, until=math.inf):
    """What one transcript line cost, in dollars at list price; 0 for one that is no new reply or
    was not written in that time. `seen` collects the ids of the replies counted."""
    import logrec
    try:
        d = json.loads(raw)
        msg = d["message"]
        u, mid = msg["usage"], msg["id"]
        at = logrec.epoch(re.sub(r"\.\d+Z$", "Z", d["timestamp"]))
    except (ValueError, KeyError, TypeError):
        return 0
    if at is None or not since <= at <= until or mid in seen:
        return 0
    seen.add(mid)
    price = price_for(msg.get("model")) or price_for("claude-opus-5-6")
    def n(key):
        return u.get(key) or 0
    return (n("input_tokens") * price["input"] + n("output_tokens") * price["output"]
            + n("cache_read_input_tokens") * price["cache_read"]
            + n("cache_creation_input_tokens") * price["input"] * 2) / 1e6  # one-hour cache writes


def next_message(lines, now):
    """What a message to this chat costs before it does anything, from the end of its transcript:
    {tokens, warm, cold, until}. Up to `until` its conversation is still cached and read at `warm`
    dollars; after that all of it is sent again, at `cold`. None when no reply shows its size. A
    chat that was shortened (/compact) and has not replied since is as long as its summary, which
    no cache holds."""
    import logrec
    short = None
    for raw in reversed(lines):
        try:
            d = json.loads(raw)
            at = logrec.epoch(re.sub(r"\.\d+Z$", "Z", d["timestamp"]))
            if d.get("subtype") == "compact_boundary":
                short = short or (d["compactMetadata"]["postTokens"], at)
                continue
            msg, u = d["message"], d["message"]["usage"]
        except (ValueError, KeyError, TypeError):
            continue
        price = price_for(msg.get("model"))
        if at is None or price is None or d.get("isSidechain"):
            continue
        n = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens",
                                        "cache_creation_input_tokens", "output_tokens"))
        n, until = short or (n, at + CACHE_S)
        return {"tokens": n, "until": until, "warm": n * price["cache_read"] / 1e6,
                "cold": n * price["input"] * 2 / 1e6}
    return None


def stamp(folder, root):
    """Write price.json for the lead's current model into `folder`, then return `folder`. Never raises."""
    try:
        import panes  # imported here: panes imports cli, which imports this module
        price = price_for(lead_model(panes.lead_transcript(root)))
        if price:
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".price-")
            with os.fdopen(fd, "w") as f:
                json.dump(price, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, Path(folder) / "price.json")
    except Exception:  # noqa: S110 - the panel just keeps its fallback price
        pass
    return folder
