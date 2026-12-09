# shellcheck shell=bash
# Sourced by bin/qwen (uses its A, RUN, STATE, CONF, HERE and die): what a sandbox may not see.
# hide_list: the $CONF/hide paths, ~ expanded and resolved, one per line.
hide_list() {
  local line
  while IFS= read -r line || [ -n "$line" ]; do
    case $line in ''|'#'*) continue ;; esac
    case $line in \~|\~/*) line=$HOME${line#\~} ;; esac
    realpath -m -- "$line"
  done < "$CONF/hide"
}
# hide_paths <top>: cover each $CONF/hide path inside <top> with an empty folder or file (A+=).
hide_paths() {
  local p
  while IFS= read -r p; do
    case "$p/" in "$1"/?*) ;; *) continue ;; esac
    if [ -d "$p" ]; then A+=(--tmpfs "$p")
    elif [ -e "$p" ] || [ -L "$p" ]; then A+=(--ro-bind /dev/null "$p"); fi
  done < <(hide_list)
}
# secret_names <dir>: secret-looking files under <dir> (.env, keys, .netrc, ...), NUL-separated.
secret_names() {
  find "$1" -xdev \( -name .git -o -name node_modules \) -prune -o -type f \( \
    -name .env -o -name '.env.*' ! -name .env.example -o -name '*.pem' -o -name '*.key' -o -name '.credentials*' \
    -o -name 'id_rsa*' -o -name 'id_ed25519*' -o -name 'id_ecdsa*' -o -name 'id_dsa*' -o -name '*.p12' -o -name '*.pfx' \
    -o -name .netrc -o -name .npmrc -o -name .pypirc -o -name '*.kdbx' -o -name .git-credentials \) -print0 2>/dev/null
}
# mask_secrets <mount> <git dir>: with the web on, files that hold keys or tokens must not be
# readable (any shell command could send them out): each one in the mount is covered by an
# empty read-only file, and the git config (remote URLs can carry a token) is replaced by a
# copy with user:password@ blanked. Adds to A. Files Qwen creates later are its own.
mask_secrets() {
  local mnt=$1 gitdir=$2 f n=0
  : > "$RUN/empty"; chmod 444 "$RUN/empty"; QWEN_KEEP_FILE="$CONF/keep" python3 -I "$HERE/qwen-ignored" "$mnt" > "$RUN/ignored" || die "refusing the web: cannot list the ignored files in $mnt"
  while IFS= read -r -d '' f; do  # secret-looking names, then every git-ignored path (bin/qwen-ignored)
    n=$((n + 1)); [ "$n" -le 2000 ] || die "refusing the web: over 2000 ignored or secret-looking paths in $mnt"
    case $f in ro:*) A+=(--ro-bind "${f#ro:}" "${f#ro:}") ;; */) A+=(--tmpfs "${f%/}" --remount-ro "${f%/}") ;; *) A+=(--ro-bind "$RUN/empty" "$f") ;; esac
  done < <(secret_names "$mnt"
    cat "$RUN/ignored")
  if [ -n "$gitdir" ] && [ -f "$gitdir/config" ]; then
    sed -E 's#(://)[^/@[:space:]]+@#\1#g' "$gitdir/config" > "$RUN/gitconfig"
    A+=(--ro-bind "$RUN/gitconfig" "$gitdir/config")
  fi
  [ -n "$gitdir" ] && [ -f "$gitdir/.git-credentials" ] && A+=(--ro-bind "$RUN/empty" "$gitdir/.git-credentials")
  # Requests to the repo's Claude lead (a hidden folder Qwen needs, say): one file per repo,
  # outside it; mates shows them to the lead (`mates requests`), which decides. Wai is not asked.
  # A hand launch mounts its hand worktree (mates/hand.py); the lead runs in the checkout that
  # worktree belongs to, and mates/leadrequests.py names the file after that checkout.
  local req="$STATE/requests" who=$mnt key
  [ -z "$HAND" ] || who=${mnt%/.claude/worktrees/mates-qwen-0}
  key=$(printf %s "$who" | tr -c 'A-Za-z0-9' '-')
  mkdir -p "$req"; chmod 700 "$req"; touch "$req/$key.md"
  [ "$(stat -c %s "$req/$key.md")" -le 65536 ] || : > "$req/$key.md"  # a runaway writer cannot grow it forever
  A+=(--bind "$req/$key.md" /run/qwen/requests.md)
  return 0
}
# bind_usable <owner's checkout> <copy>: a hand launch works in a copy holding only committed
# files, so the checkout's tool folders (virtualenvs, node_modules, build output) and kept folders
# without secret-looking files (bin/qwen-ignored --usable) are bound in at the same paths,
# READ-ONLY: Qwen has the web, and that code runs as Wai later. Never a link (in the checkout or
# the copy), a hide-list path, or a secret-looking file inside them. After mask_secrets (a later
# bind wins); adds to A.
bind_usable() {
  local src=$1 dst=$2 rel s d h f hidden n=0
  hidden=$(hide_list)
  QWEN_KEEP_FILE="$CONF/keep" python3 -I "$HERE/qwen-ignored" --usable "$src" > "$RUN/usable" || die "refusing the web: cannot list the usable folders in $src"
  while IFS= read -r -d '' rel; do
    s=$src/$rel d=$dst/$rel
    while IFS= read -r h; do
      [ -n "$h" ] || continue
      case "$s/" in "$h"/*) continue 2 ;; esac
      case "$h/" in "$s"/*) continue 2 ;; esac
    done <<< "$hidden"
    [ "$(realpath -e -- "$s" 2>/dev/null)" = "$s" ] || continue  # gone, or a link on the way
    [ -d "$s" ] || continue
    [ "$(realpath -m -- "$d")" = "$d" ] || continue  # a link in the copy would aim the bind elsewhere
    [ -d "$d" ] || { [ ! -e "$d" ] && mkdir -p -- "$d"; } || continue
    A+=(--ro-bind "$s" "$d")
    while IFS= read -r -d '' f; do
      n=$((n + 1)); [ "$n" -le 2000 ] || die "refusing the web: over 2000 secret-looking files in the folders of $src"
      A+=(--ro-bind "$RUN/empty" "$d${f#"$s"}")
    done < <(secret_names "$s")
  done < "$RUN/usable"
}
