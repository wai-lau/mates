# shellcheck shell=bash
# shellcheck disable=SC2015  # `cond && [ -d x ] || die`: the die on either failure is the point
# Repo and safety checks (resolve, lock, refuse secrets); sourced by bin/qwen, which owns the
# globals they set (TOP, GITADMIN, GITDIR).

# --- Finding the repo, without trusting anything Qwen can write -------------------------
# The rule: on the host, the folder qwen mounts is hostile. No interpreter is started from
# it (see CWD above) and no path inside it is followed (see digest: a CLAUDE.md link).
# Host git is never run to discover the repo: a .git file or config planted in a folder
# Qwen writes (for example <worktree>/.mates/, which `mates check` runs from) would steer
# it to another checkout or to $HOME. Instead:
#   - the top is QWEN_ROOT when set (mates sets it), and the cwd must be inside it; plain
#     `qwen` finds the nearest .git above the cwd, and refuses inside any .mates folder;
#   - a .git dir must not be a symlink or carry a commondir file; a .git file must point
#     at <shared git dir>/worktrees/<name> whose gitdir file points back at this .git, or
#     at a submodule git dir whose core.worktree is this top;
#   - core.worktree, wherever set, must be this top, and the configs may not use include;
#   - the top and the git dirs may not be /, $HOME or above it, or a secret path.

# lead_checkout <folder> <shared git dir>: status 0 if <folder>/.git is a plain gitfile that
# points at <shared git dir> (a submodule's own main checkout).
lead_checkout() {
  local line
  [ -n "$1" ] && [ -f "$1/.git" ] && [ ! -L "$1/.git" ] || return 1
  line=$(first_line "$1/.git") && [ "${line#gitdir: }" != "$line" ] || return 1
  [ "$(rp "$(rel_to "$1" "${line#gitdir: }")")" = "$2" ]
}

check_git_config() { # <config file> <git dir its relative paths start from> <top> [<shared git dir>]
  # With a 4th argument (the shared config, seen from a linked worktree): git ignores the
  # shared core.worktree there, so it may also name the main checkout of that git dir
  # (a submodule's own checkout), and nothing else.
  local f=$1 v w
  [ -e "$f" ] || return 0
  git config --file "$f" --list >/dev/null 2>&1 || die "refusing: cannot parse $f"
  git config --file "$f" --name-only --list | grep -qiE '^include(if)?\.' && die "refusing: $f uses include"
  while IFS= read -r v; do
    w=$(rp "$(rel_to "$2" "$v")")
    [ "$w" = "$3" ] && continue
    [ -n "${4:-}" ] && lead_checkout "$w" "$4" && continue
    die "refusing: core.worktree in $f points away from $3 ($v)"
  done < <(git config --file "$f" --get-all core.worktree || true)
}

forbidden_dir() { # status 0 if this folder must never be mounted
  [ "$1" = / ] && return 0
  case "$HOME/" in "$1"/*) return 0 ;; esac
  refuse_secret "$1"
}

resolve_repo() { # sets TOP, GITADMIN (this checkout's git dir), GITDIR (the shared git dir)
  local cwd=$CWD root d adm common line src
  if [ -n "${QWEN_ROOT:-}" ]; then
    root=$(rp "$QWEN_ROOT") && [ -d "$root" ] || die "QWEN_ROOT is not a folder: $QWEN_ROOT"
    case "$cwd/" in "$root"/*) ;; *) die "refusing: $cwd is not inside QWEN_ROOT ($root)" ;; esac
  else
    case "$cwd/" in */.mates/*) die "refusing to find the repo from inside a .mates folder (set QWEN_ROOT)" ;; esac
    # Run by hand, qwen mounts only a git repo under ~/src (owner rule, 2026-11-18: only git repos under
    # ~/src; otherwise refusing is correct, then qwen should not be running in ~/src
    # directly, only in subfolders that are git repos): a repo's history shows and undoes every edit).
    # QWEN_SRC moves that folder, for the tests. The .git search stops at the project's top folder,
    # ~/src/<name>: above it is $HOME, itself a repo.
    src=$(rp "${QWEN_SRC:-$HOME/src}") || die "run qwen from a project under ~/src (there is no ${QWEN_SRC:-$HOME/src})"
    case "$cwd/" in "$src"/?*/) ;; *) die "run qwen from a project under $src: only those may be mounted ($cwd is not in one)" ;; esac
    d=$cwd
    until [ -e "$d/.git" ] || [ -L "$d/.git" ]; do
      if [ "$(dirname "$d")" = "$src" ]; then d=""; break; fi
      d=$(dirname "$d")
    done
    [ -n "$d" ] || die "run qwen inside a git repo under $src ($cwd is in none; git init it first)"
    root=$d
  fi
  forbidden_dir "$root" && die "refusing to mount $root (/, your home or above it, or a secret path)"
  if [ -L "$root/.git" ]; then die "refusing: $root/.git is a symlink"
  elif [ -d "$root/.git" ]; then
    adm=$root/.git; common=$adm
    [ ! -e "$adm/commondir" ] || die "refusing: $adm has a commondir file"
  elif [ -f "$root/.git" ]; then
    line=$(first_line "$root/.git") && [ "${line#gitdir: }" != "$line" ] || die "refusing: $root/.git is not a gitfile"
    adm=$(rp "$(rel_to "$root" "${line#gitdir: }")") && [ -d "$adm" ] || die "refusing: $root/.git points at no folder"
    if [ -e "$adm/commondir" ]; then
      line=$(first_line "$adm/commondir") && common=$(rp "$(rel_to "$adm" "$line")") || die "refusing: bad $adm/commondir"
      [ "$(dirname "$adm")" = "$common/worktrees" ] || die "refusing: $adm is not a worktree folder of $common"
      line=$(first_line "$adm/gitdir" 2>/dev/null) && [ "$(rp "$(rel_to "$adm" "$line")")" = "$root/.git" ] \
        || die "refusing: $adm belongs to another worktree, not $root"
    else
      common=$adm  # a submodule's git dir: it must name this top as its work tree
      [ -n "$(git config --file "$adm/config" --get-all core.worktree 2>/dev/null)" ] \
        || die "refusing: $root/.git points at $adm, which is neither a worktree nor this submodule's git dir"
    fi
  else die "refusing: $root/.git is neither a folder nor a file"
  fi
  for d in "$adm" "$common"; do
    forbidden_dir "$d" && die "refusing to mount git dir $d (/, your home or above it, or a secret path)"
  done
  # Relative core.worktree values in the shared files start from the shared git dir.
  if [ "$adm" = "$common" ]; then check_git_config "$common/config" "$common" "$root"
  else check_git_config "$common/config" "$common" "$root" "$common"; fi
  check_git_config "$common/config.worktree" "$common" "$root"
  [ "$adm" = "$common" ] || { check_git_config "$adm/config" "$adm" "$root"; check_git_config "$adm/config.worktree" "$adm" "$root"; }
  # shellcheck disable=SC2034  # read by bin/qwen, which sources this file
  TOP=$root GITADMIN=$adm GITDIR=$common
}

# GPU lock for hosaka (it will not start while a live pid holds one). TUI runs only.
take_lock() {
  mkdir -p "$STATE/locks"
  LOCK=$STATE/locks/$$
  echo opencode > "$LOCK"
}

refuse_secret() { # path -> status 0 if it must not go in
  local p; p=$(readlink -f "$1" 2>/dev/null || echo "$1")
  case $p in "$HOME"/.ssh*|"$HOME"/.gnupg*|"$HOME"/.secrets*|"$HOME"/.claude*|"$HOME"/.config/gh*) return 0 ;; esac
  case ${p##*/} in .env|.env.*|*.pem|*.key|.credentials*) return 0 ;; esac
  return 1
}

# safe_ancestry <path>: status 0 if it and every folder above it is owned by us or root and
# writable by no one else (mates/fsutil.py safe_ancestry, the same rule).
safe_ancestry() {
  local p u m me; me=$(id -u)
  p=$(realpath -e -- "$1" 2>/dev/null) || return 1
  while :; do
    read -r u m < <(stat -c '%u %a' -- "$p" 2>/dev/null) || return 1
    { [ "$u" = 0 ] || [ "$u" = "$me" ]; } && (( (8#$m & 8#022) == 0 )) || return 1
    [ "$p" = / ] && return 0
    p=$(dirname "$p")
  done
}

# private_dir: print a fresh mode-700 folder under the user runtime folder (mates/fsutil.py
# private_cwd's rule): not /tmp, where another account could plant files the call reads.
private_dir() {
  local b
  for b in "${XDG_RUNTIME_DIR:-}" "/run/user/$(id -u)"; do
    [ -n "$b" ] && [ -d "$b" ] && safe_ancestry "$b" && { mktemp -d "${b%/}/qwen-digest.XXXXXX"; return; }
  done
  return 1
}
