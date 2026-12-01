# shellcheck shell=bash
# Sourced by bin/qwen (uses its A, RUN, STATE, CONF, HERE and die): what a sandbox may not see.
# hide_paths <top>: cover each $CONF/hide path inside <top> with an empty folder or file (A+=).
hide_paths() {
  local line p
  while IFS= read -r line || [ -n "$line" ]; do
    case $line in ''|'#'*) continue ;; esac
    case $line in \~|\~/*) line=$HOME${line#\~} ;; esac
    p=$(realpath -m -- "$line")
    case "$p/" in "$1"/?*) ;; *) continue ;; esac
    if [ -d "$p" ]; then A+=(--tmpfs "$p")
    elif [ -e "$p" ] || [ -L "$p" ]; then A+=(--ro-bind /dev/null "$p"); fi
  done < "$CONF/hide"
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
  done < <(find "$mnt" -xdev \( -name .git -o -name node_modules \) -prune -o -type f \( \
    -name .env -o -name '.env.*' ! -name .env.example -o -name '*.pem' -o -name '*.key' -o -name '.credentials*' \
    -o -name 'id_rsa*' -o -name 'id_ed25519*' -o -name 'id_ecdsa*' -o -name 'id_dsa*' -o -name '*.p12' -o -name '*.pfx' \
    -o -name .netrc -o -name .npmrc -o -name .pypirc -o -name '*.kdbx' -o -name .git-credentials \) -print0 2>/dev/null
    cat "$RUN/ignored")
  if [ -n "$gitdir" ] && [ -f "$gitdir/config" ]; then
    sed -E 's#(://)[^/@[:space:]]+@#\1#g' "$gitdir/config" > "$RUN/gitconfig"
    A+=(--ro-bind "$RUN/gitconfig" "$gitdir/config")
  fi
  [ -n "$gitdir" ] && [ -f "$gitdir/.git-credentials" ] && A+=(--ro-bind "$RUN/empty" "$gitdir/.git-credentials")
  # Requests to the repo's Claude lead (a hidden folder Qwen needs, say): one file per repo,
  # outside it; mates shows them to the lead (`mates requests`), which decides. Wai is not asked.
  local req="$STATE/requests" key; key=$(printf %s "$mnt" | tr -c 'A-Za-z0-9' '-')
  mkdir -p "$req"; chmod 700 "$req"; touch "$req/$key.md"
  [ "$(stat -c %s "$req/$key.md")" -le 65536 ] || : > "$req/$key.md"  # a runaway writer cannot grow it forever
  A+=(--bind "$req/$key.md" /run/qwen/requests.md)
  return 0
}
