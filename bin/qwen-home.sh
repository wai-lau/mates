# shellcheck shell=bash
# Sandbox home and CLAUDE.md digest functions; sourced by bin/qwen.

# repo_claude_md <out>: copy the repo's CLAUDE.md to <out> without following any path Qwen
# can write. In a worktree (every mates pane) it is the main checkout's committed file, read
# from git objects; elsewhere $TOP/CLAUDE.md, only if it is a plain file (no link, no fifo).
repo_claude_md() {
  if [ "$GITADMIN" != "$GITDIR" ] && [ "$(dirname "$GITADMIN")" = "$GITDIR/worktrees" ]; then
    [ "$(git --git-dir="$GITDIR" cat-file -t HEAD:CLAUDE.md 2>/dev/null)" = blob ] || return 1
    git --git-dir="$GITDIR" cat-file blob HEAD:CLAUDE.md > "$1" 2>/dev/null
  else
    python3 -I -c '
import os, stat, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
st = os.fstat(fd)
if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
    sys.exit(1)
with os.fdopen(fd, "rb") as f, open(sys.argv[2], "wb") as out:
    out.write(f.read(1 << 20))' "$TOP/CLAUDE.md" "$1" 2>/dev/null
  fi
}

# digest <private dir> <label> <source copy>: print the path of its cached short version,
# writing it with Claude if missing. The source is already a private copy.
digest() {
  local dir=$1 label=$2 src=$3 sum out
  [ -s "$src" ] || return 1
  mkdir -p "$CONF/digests"
  sum=$(sha256sum "$src" | cut -c1-16); out=$CONF/digests/$sum.md
  if [ ! -s "$out" ]; then
    echo "qwen: writing a short digest of $label (one small Claude call; cached until it changes)" >&2
    mkdir -p "$dir/cwd"  # empty and private: no CLAUDE.md or settings get auto-loaded into the call
    if ! (cd "$dir/cwd" && env -u ANTHROPIC_API_KEY claude -p --output-format text --tools "" --strict-mcp-config \
          --setting-sources project --system-prompt-file "$HERE/qwen-digest-prompt.md" < "$src" > "$out.tmp" 2>/dev/null) \
       || [ ! -s "$out.tmp" ]; then
      rm -f "$out.tmp"; echo "qwen: digest failed for $label, continuing without it" >&2; return 1
    fi
    # the prompt asks for at most 150 words; cut any excess here (Qwen's context stays small)
    awk 'n >= 150 { exit } { if (n + NF <= 150) { print; n += NF } else { l = ""; for (i = 1; n < 150; i++) { l = l (l == "" ? "" : " ") $i; n++ }; print l; exit } }' \
      "$out.tmp" > "$out.cut" && mv "$out.cut" "$out.tmp"
    mv "$out.tmp" "$out"
  fi
  echo "$out"
}

# Put the global and repo digests in the sandbox home as ~/.qwen/{global,repo}.md.
stage_digests() {
  local home=$1 d
  mkdir -p "$home/.qwen"
  cp "$HERE/qwen-sandbox.md" "$home/.qwen/sandbox.md"  # no internet, repo-only: so it doesn't try
  if by_hand; then  # by hand it has the network: say so instead
    sed -i -e 's/^- No internet:.*/- Web over HTTPS only (a proxy; no local hosts, no ssh): curl, web fetch and git over https work. Git-ignored files read as empty and ignored folders are read-only (secrets stay off the web). If you need one, append a line (the folder, and why) to \/run\/qwen\/requests.md for the Claude lead, never Wai, and write elsewhere meanwhile./' -e 's/, web page or docs//' "$home/.qwen/sandbox.md"
  fi
  DTMP=$(private_dir) || { DTMP=""; echo "qwen: no private runtime folder (XDG_RUNTIME_DIR); no digests" >&2; return 0; }
  cat -- "$HOME/.claude/CLAUDE.md" > "$DTMP/global.src" 2>/dev/null || true  # Wai's own file
  # shellcheck disable=SC2088  # the label is shown in a message, never used as a path
  d=$(digest "$DTMP" "~/.claude/CLAUDE.md" "$DTMP/global.src") && cp "$d" "$home/.qwen/global.md"
  if repo_claude_md "$DTMP/repo.src"; then
    d=$(digest "$DTMP" "the repo's CLAUDE.md" "$DTMP/repo.src") && cp "$d" "$home/.qwen/repo.md"
  elif [ -e "$TOP/CLAUDE.md" ] || [ -L "$TOP/CLAUDE.md" ]; then
    echo "qwen: $TOP/CLAUDE.md is not a plain committed file; no repo digest" >&2
  fi
  rm -rf -- "$DTMP"; DTMP=""
  return 0
}

# A fresh sandbox home with the copy-in files.
make_home() {
  local home=$1 line src dest
  mkdir -p "$home"; chmod 700 "$home"  # private whatever the umask: a 775 home made mates' folder checks refuse it
  while IFS= read -r line; do
    line=${line%%#*}; line=${line//[[:space:]]/}; [ -n "$line" ] || continue
    src=${line%%:*}; dest=${line#*:}; [ "$dest" = "$line" ] && dest=${src#\~/}
    src=${src/#\~/$HOME}; dest=${dest#/}
    [ -e "$src" ] || { echo "qwen: copy-in skipped (missing): $src" >&2; continue; }
    refuse_secret "$src" && { echo "qwen: copy-in REFUSED (secret): $src" >&2; continue; }
    mkdir -p "$home/$(dirname "$dest")"; cp -rL "$src" "$home/$dest"
  done < "$CONF/copy-in"
}

# sweep_runs: remove the run folders of qwen processes that died without their EXIT trap (a killed
# pane, a crash): 38 had piled up by 2026-12-01. A folder goes when the pid in its .pid file beside
# it is dead, or, with no .pid (made before 2026-12-02), when it is over 7 days old. A live pid,
# even a reused one, keeps it.
sweep_runs() {
  local d p
  for d in "$STATE"/run.??????; do
    if [ ! -d "$d" ] || [ -L "$d" ]; then continue; fi
    if [ -f "$d.pid" ]; then
      p=$(head -c 16 "$d.pid"); case $p in ''|*[!0-9]*) continue ;; esac
      kill -0 "$p" 2>/dev/null && continue
    else
      [ -n "$(find "$d" -maxdepth 0 -mtime +7)" ] || continue
    fi
    rm -rf -- "$d"; rm -f -- "$d.pid"
  done
}

