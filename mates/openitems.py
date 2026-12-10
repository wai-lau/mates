"""The open-items doc (OPEN-QUESTIONS.md) as text: find a section, add items to it, and keep the
item sections in order (Open, Offers, Your checks) with one number running top to bottom."""
import re

NONE_LINE = re.compile(r"^[ \t]*none\.?[ \t]*$", re.I | re.M)


def _section(text, name):
    """(start, end) of the body of the `## name` section in `text`, or None."""
    m = re.search(r"^## " + re.escape(name) + r"[ \t]*\n", text, re.M)
    if not m:
        return None
    nxt = re.search(r"^## ", text[m.end():], re.M)
    return m.end(), m.end() + nxt.start() if nxt else len(text)


ITEM_SECTIONS = ("Open", "Offers", "Your checks")  # in this order (owner rule, 2026-12-10)


def _order_sections(text):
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


def renumber(text):
    """Number the bold items (`**N.`) of Open, Offers and Your checks once, top to bottom, in that
    section order: an item added to an earlier section shifts the ones below it."""
    text = _order_sections(text)
    n = 0
    spans = sorted(s for s in (_section(text, name) for name in ITEM_SECTIONS) if s)
    out, last = [], 0
    for a, b in spans:
        def bump(m):
            nonlocal n
            n += 1
            return f"**{n}."
        out.append(text[last:a])
        out.append(re.sub(r"^\*\*\d+\.", bump, text[a:b], flags=re.M))
        last = b
    return "".join(out) + text[last:]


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
