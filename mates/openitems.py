"""The open-items doc (OPEN-QUESTIONS.md) as text: find a section, add items to it, keep the item
sections in order (Open, Offers, Your checks) and have new items numbered."""
import re
import subprocess
import sys
from pathlib import Path

# What starts an item: `**SOX-2.`, a plain `**3.` from before 2026-12-26, or `**NEW.`, which has
# no number yet.
NUMBER = r"(?:[A-Z][A-Z0-9]{2}-\d+|\d+|NEW)"

NONE_LINE = re.compile(r"^[ \t]*none\.?[ \t]*$", re.I | re.M)


def _section(text, name):
    """(start, end) of the body of the `## name` section in `text`, or None."""
    m = re.search(r"^## " + re.escape(name) + r"[ \t]*\n", text, re.M)
    if not m:
        return None
    nxt = re.search(r"^## ", text[m.end():], re.M)
    return m.end(), m.end() + nxt.start() if nxt else len(text)


ITEM_SECTIONS = ("Open", "Offers", "Your checks")  # in this order (owner rule, 2026-12-10)


def order_sections(text):
    """Move the Open, Offers and Your checks sections (heading and body) into that order, at the
    place of the first of them; other sections stay where they are."""
    found = []
    for name in ITEM_SECTIONS:
        m = re.search(r"^## " + re.escape(name) + r"[ \t]*\n", text, re.M)
        if m:
            span = _section(text, name)
            found.append((m.start(), span[1], name))
    if len(found) < 2 or [f[2] for f in sorted(found)] == [f[2] for f in found]:
        return text
    at = min(f[0] for f in found)
    blocks = {name: text[a:b].rstrip("\n") + "\n\n" for a, b, name in found}
    for a, b, _ in sorted(found, reverse=True):
        text = text[:a] + text[b:]
    return text[:at] + "".join(blocks[n] for n in ITEM_SECTIONS if n in blocks) + text[at:]


def number_new(path):
    """Have ~/.claude/issue.py number the `**NEW.` items of the doc at `path`: SOX-2, one counter
    per project that only goes up, so an item keeps its number for good (owner rule, 2026-12-26).
    Returns None, or why they have none yet: they then stay NEW, and are shown as that."""
    issuer = Path.home() / ".claude" / "issue.py"
    if not issuer.is_file():
        return f"there is no {issuer}"
    try:
        r = subprocess.run([sys.executable, str(issuer), "fill", str(path)], capture_output=True,
                           text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return str(e)
    return None if r.returncode == 0 else (r.stderr or r.stdout).strip()[-300:] or "issue.py failed"


def _add_to(text, name, entries, before):
    """Put `entries` at the end of the `## name` section (made, ahead of `## before` or at the end,
    if missing), dropping the section's placeholder `None.` line."""
    if not entries:
        return text
    span = _section(text, name)
    if not span:
        nxt = re.search(r"^## " + re.escape(before) + r"[ \t]*$", text, re.M)
        at = nxt.start() if nxt else len(text)
        tail = ("\n" + text[at:]) if nxt else ""
        return text[:at].rstrip("\n") + f"\n\n## {name}\n\n" + entries + tail
    body = NONE_LINE.sub("", text[span[0]:span[1]]).strip("\n")
    body = ((body + "\n\n") if body else "") + entries
    rest = ("\n" + text[span[1]:]) if text[span[1]:] else ""
    return text[:span[0]] + "\n" + body.rstrip("\n") + "\n" + rest
