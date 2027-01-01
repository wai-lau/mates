"""Brief loading, guard flags on a worker's diff, and authorship redaction.

Guard flags tell the lead when it must read the full diff: a file the brief
did not name, a test touched, a test skipped, an assertion removed, anything
under .mates/, text that names a model (authorship), a hooks or `.git*` file (git could run
it as Wai), a manifest or lockfile a `mates runtime` build reads (in the build
sandbox, with registry-only network), a file that runs or instructs a lead outside the sandbox once merged
(`owner-side`), a link, or an exec bit. `needs_ack` names the flags merge refuses
until the lead acknowledges their kind.
"""
import fnmatch
import json
import posixpath
import re
from pathlib import Path

TEST_FILE = re.compile(r"(^|/)(tests?|spec|__tests__)/|(^|/)test_[^/]*$|_test\.[a-z]+$|\.(test|spec)\.[a-z]+$")
SKIP = re.compile(r"pytest\.mark\.(skip|xfail)|unittest\.skip|\bxit\(|\.only\(|\bt\.Skip\(|\bskip\(")
ASSERT = re.compile(r"\bassert|expect\(|\.should\b|assertEqual|assertTrue")
HOOK_DIRS = (".githooks", ".husky")
MANIFEST = re.compile(r"^(pyproject\.toml|uv\.lock|requirements[^/]*\.txt|package\.json|package-lock\.json"
                      r"|Cargo\.toml|Cargo\.lock)$")
# Files that run as Wai, or instruct a lead, outside the sandbox once merged (security audit
# 2026-11-13, finding 4): Claude Code settings, commands and instructions; direnv; build and
# test entry points; CI; editor tasks; package-manager configs.
OWNER_SIDE = re.compile(r"""^(?:.*/)?(?:
    \.claude/.* | \.mcp\.json | CLAUDE(?:\.local)?\.md | AGENTS\.md
  | \.envrc
  | (?:GNU)?[Mm]akefile | [Jj]ustfile | Taskfile\.ya?ml
  | conftest\.py | setup\.py | noxfile\.py | tox\.ini | \.pre-commit-config\.yaml
  | \.github/.* | \.gitlab-ci\.yml | \.circleci/.* | \.vscode/.* | \.idea/.*
  | \.npmrc | \.yarnrc(?:\.yml)? | \.pypirc | pip\.conf | uv\.toml
)$""", re.X)
INDEX_MODE = re.compile(r"^index [0-9a-f]+\.\.[0-9a-f]+ (\d{6})$")
LINK_MODE, EXEC_MODE = "120000", "100755"
# Flag kinds merge refuses until `--ack` names them: each runs something as Wai. A
# `.gitignore` keeps its hook-path flag (it is a `.git*` file) but runs nothing.
ACK_KINDS = ("owner-side", "symlink", "exec-bit", "hook-path", "runtime-input")
# An added line that quotes or credits the owner: the lead checks it against the brief (a Qwen
# invented an owner quote and "owner-approved" relays in an archaeology entry, 2026-11-12).
# Beside a quote, the owner's name alone does not count: in a story with a character of that name
# it flagged 12 of 13 tasks (the retro for 2026-12-23), so a real one stood out from nothing. What
# does count:
# the words owner, approved and decided, and the name said to have said, asked or decided
# something, signing the quote, or beside a date.
_SAID = (r"(?:said|says|asks?|asked|wants?|wanted|told|tells|chose|chooses|picks|picked"
         r"|confirm(?:s|ed)|agree[sd]|wrote|writes|prefers|preferred|likes|liked|request(?:s|ed)"
         r"|rule[sd]|insist(?:s|ed)|answer(?:s|ed)|repli(?:es|ed)|note[sd]|call(?:s|ed)"
         r"|okay(?:s|ed)|sign(?:s|ed))")
CREDIT = re.compile(rf"""
    \b(?:owner|approved|approval|decided)\b
  | \bwai\b (?:\W+\w+){{0,3}}? \W+ {_SAID}\b               # Wai said, Wai has now asked
  | \b(?:said|asked|told|requested|wanted|chosen|confirmed|written|signed|per|quoting|according)
      (?:\s+(?:to|by|from|of))? \s+ wai\b                  # as asked by Wai, per Wai
  | \bwai['\u2019]s \s+ (?:\w+\s+)? (?:words?|rule|decision|call|ask|request|answer|yes|ok
      |quote|wish|instructions?|message|note|choice|pick)\b           # Wai's own words
  | \bwai\b [^"\u201c.]{{0,40}} :                          # the name, then a colon
  | \(\s*wai\b | \bwai\s*\)                                # "..." (Wai)
  | ["\u201d'\u2019] \s* (?:[\u2014\u2013-]+|,) \s* wai\b  # "..." -- Wai
""", re.I | re.X)
NAME = re.compile(r"\bwai\b", re.I)
DATE = re.compile(r"\b(?:20\d\d-)?\d\d-\d\d\b")
QUOTED = re.compile(r"\"[^\"]+\"|'[^']+'")
AUTHORSHIP = re.compile(r"\b(qwen|claude|anthropic|gpt|llm|language model|ai[- ]generated|as an ai)\b", re.I)


def load_brief(path) -> dict:
    with open(path) as f:
        b = json.load(f)
    for k in ("goal", "files", "constraints"):
        if k not in b:
            raise ValueError(f"brief missing {k!r}")
    if not str(b["goal"]).strip() or not b["files"]:
        raise ValueError("brief needs a goal and at least one file")
    return b


_ESC = {"a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}


def _unquote(p: str) -> str:
    """Undo git's C-style quoting of a path (`"b/caf\\303\\251"` -> `b/café`)."""
    if len(p) < 2 or not (p.startswith('"') and p.endswith('"')):
        return p
    out, i, body = bytearray(), 0, p[1:-1]
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            nxt, oct3 = body[i + 1], body[i + 1:i + 4]
            if len(oct3) == 3 and all(ch in "01234567" for ch in oct3):
                out.append(int(oct3, 8) & 0xFF)
                i += 4
                continue
            out += _ESC.get(nxt, nxt).encode()
            i += 2
            continue
        out += c.encode()
        i += 1
    return out.decode("utf-8", "replace")


def _name(header: str) -> str:
    """The name in a `---`/`+++` line. git ends one holding a space with a tab, which kept would
    hide `x b/Makefile` from the owner-side flag; a name with a real tab is quoted, so one
    trailing tab is always git's."""
    return header[4:].removesuffix("\t")


def _files(diff_text: str):
    """Yield (path, added_lines, removed_lines, new_modes) per file in a unified diff:
    new_modes holds the modes of the file's `new file mode` / `new mode` / `index a..b <mode>` header lines,
    read only before its first hunk, like the paths. The path
    comes from the `diff --git` line (so a binary file counts too), then from the
    `---`/`+++` headers, which are read only before the file's first hunk: a hunk
    line such as `+++ b/x` (an added `++ b/x`) cannot rename the file."""
    path, minus, added, removed, in_hunk, modes = None, None, [], [], False, set()
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            if path:
                yield path, added, removed, modes
            path, minus, added, removed, in_hunk, modes = None, None, [], [], False, set()
            rest = line[len("diff --git "):]
            if rest.endswith('"'):  # git quotes a name with odd characters: "b/..."
                start = rest.rfind(' "b/')
                path = _unquote(rest[start + 1:])[2:] if start >= 0 else None
            else:
                a, sep, b = rest.partition(" b/")
                path = b if sep else None
        elif not in_hunk and line.startswith(("new file mode ", "new mode ")):
            modes.add(line.rsplit(" ", 1)[1])
        elif not in_hunk and (im := INDEX_MODE.match(line)):
            modes.add(im.group(1))  # git writes the mode here, and only here, when it did not change
        elif not in_hunk and line.startswith("--- "):
            minus = _unquote(_name(line)).removeprefix("a/")
        elif not in_hunk and line.startswith("+++ "):
            p = _unquote(_name(line))
            path = minus if p == "/dev/null" else p.removeprefix("b/")
        elif line.startswith("@@"):
            in_hunk = True
        elif path and in_hunk and line.startswith("+"):
            added.append(line[1:])
        elif path and in_hunk and line.startswith("-"):
            removed.append(line[1:])
    if path:
        yield path, added, removed, modes


def _under(path, d):
    return path == d or path.startswith(d + "/")


def _hook_dirs(hooks_path):
    """The repo-relative hooks folders: .githooks/, .husky/ and core.hooksPath when it
    names a folder inside the repo."""
    out = list(HOOK_DIRS)
    if hooks_path and not posixpath.isabs(hooks_path):
        d = posixpath.normpath(hooks_path)
        if d not in (".", "") and not d.startswith("../"):
            out.append(d)
    return out


def quotes_owner(line: str) -> bool:
    """Whether a line holds a quote and credits the owner with it: CREDIT, or the name and date."""
    return bool(QUOTED.search(line) and
                (CREDIT.search(line) or (NAME.search(line) and DATE.search(line))))


def generated_patterns(root) -> list[str]:
    """The repo's own list of generated report files, `<root>/.mates/generated`: one path pattern a
    line, `#` for a comment. Read from the lead's checkout, never Qwen's worktree. A pattern whose
    file name is all wildcards (`*`, `reviews/*`) would cover any file, so it is passed over."""
    try:
        text = (Path(root) / ".mates" / "generated").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    lines = [ln.split("#", 1)[0].strip() for ln in text.splitlines()]
    return [p for p in lines if re.search(r"\w", re.sub(r"\[[^]]*\]", "", posixpath.basename(p)))]


def _generated(path, patterns):
    """Whether `path` matches a pattern, part by part: a `*` never crosses a `/`."""
    parts = path.split("/")
    return any(len(pp) == len(parts) and all(map(fnmatch.fnmatchcase, parts, pp))
               for pp in (p.split("/") for p in patterns))


def owner_quote_lines(diff_text: str) -> list[tuple[str, str]]:
    """(path, added line) for each added line that raised an owner-quote flag."""
    moved = _removed_texts(diff_text)
    return [(path, l) for path, added, _, _ in _files(diff_text) for l in added
            if quotes_owner(l) and l.strip() not in moved]


def _removed_texts(diff_text: str) -> set[str]:
    """The text of all removed lines in the diff, for move detection."""
    return {l.strip() for _, _, removed, _ in _files(diff_text) for l in removed}


def guard_flags(diff_text: str, brief_files: list[str], hooks_path=None, runtime_files=(),
                binary_paths=(), generated=(), proofs=()) -> list[str]:
    """The flags of a diff. `generated` (generated_patterns) leaves a file out of `unnamed-file`,
    and only when nothing else about it raised a flag. A path in `proofs` is a copy of the lead's
    own proof file (review.py:_proof_copies), made to run the check: no test that Qwen wrote or
    bent, so no `test-file` flag, and `unnamed-file` as for a generated one."""
    named = set(brief_files)
    hook_dirs = _hook_dirs(hooks_path)
    runtime = set(runtime_files)
    binary = set(binary_paths)
    # Moved lines (removed and re-added unchanged) are not new text, so they raise no
    # owner-quote or authorship flag: that would flag 6 false positives in a split.
    moved = _removed_texts(diff_text)
    flags = []
    for path, added, removed, modes in _files(diff_text):
        before = len(flags)
        if path.startswith(".mates/") or path == ".mates":
            flags.append(f"mates-dir:{path}")
        if any(_under(path, d) for d in hook_dirs) or posixpath.basename(path).startswith((".git", ".lfsconfig")):
            flags.append(f"hook-path:{path}")
        if OWNER_SIDE.match(path):
            flags.append(f"owner-side:{path}")
        if LINK_MODE in modes:
            flags.append(f"symlink:{path}")
        if EXEC_MODE in modes:
            flags.append(f"exec-bit:{path}")
        if path in binary:
            flags.append(f"binary:{path}")
        if path in runtime or MANIFEST.match(posixpath.basename(path)):
            flags.append(f"runtime-input:{path}")
        if TEST_FILE.search(path):
            if path not in proofs:
                flags.append(f"test-file:{path}")
            if path not in proofs and any(SKIP.search(l) for l in added):
                flags.append(f"test-skipped:{path}")
            if any(ASSERT.search(l) for l in removed):
                flags.append(f"assertion-removed:{path}")
        if any(quotes_owner(l) and l.strip() not in moved for l in added):
            flags.append(f"owner-quote:{path}")
        if any(AUTHORSHIP.search(l) and l.strip() not in moved for l in added):
            flags.append(f"authorship:{path}")
        if path not in named and (len(flags) > before or not (
                path in proofs or _generated(path, generated))):
            flags.append(f"unnamed-file:{path}")
    return flags


def reads_proofs(check_cmd) -> bool:
    """Whether a check reads the lead's proof files, which Qwen cannot edit."""
    return bool(check_cmd) and ("MATES_PROOFS" in check_cmd or ".mates/proofs" in check_cmd)


def needs_ack(flags, check_cmd=None) -> list[str]:
    """The flags merge refuses until `--ack` names each one, kind and path. A changed test file
    counts when the check reads no proof file: Qwen could have edited the test it passes."""
    kinds = ACK_KINDS if reads_proofs(check_cmd) else (*ACK_KINDS, "test-file")
    return [f for f in flags if f.split(":", 1)[0] in kinds
            and not (f.startswith("hook-path:") and posixpath.basename(f.split(":", 1)[1]) == ".gitignore")]


def redact_authorship(diff_text: str) -> str:
    return AUTHORSHIP.sub("[redacted]", diff_text)
