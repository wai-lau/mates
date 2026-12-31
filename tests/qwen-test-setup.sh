# Shared setup for the bin/qwen shell tests (sourced): temp dirs, PATH stubs, test repos and check().
# shellcheck shell=bash disable=SC2034
set -uo pipefail
HERE=$(cd "$(dirname "$0")/.." && pwd)
QWEN=$HERE/bin/qwen
command -v bwrap >/dev/null || { echo "SKIP: bwrap not installed"; exit 0; }

T=$(mktemp -d)
RT=""
cleanup() { pkill -f "$T/stub/ollama" 2>/dev/null; rm -rf "$T"; [ -z "$RT" ] || rm -rf "$RT"; [ -z "${RT2:-}" ] || rm -rf "$RT2"; [ -z "${PF:-}" ] || rm -rf "$PF"; }
trap cleanup EXIT

mkdir -p "$T/stub" "$T/state" "$T/config"
stub() { printf '#!/bin/sh\n%s\n' "$2" > "$T/stub/$1"; chmod +x "$T/stub/$1"; }
stub pgrep 'exit 1'
# no exec: pkill -f finds it by path
stub ollama "touch '$T/ollama-started'; echo \"\$LLAMA_ARG_SLOT_SAVE_PATH\" > '$T/slot-path'
sleep 3"
stub curl "echo \"\$*\" >> '$T/curl.log'; exit 0"
stub systemctl "echo \"\$*\" >> '$T/systemctl.log'; exit 0"
stub claude 'exit 1'
stub pbcopy "cat > '$T/pbcopy.out'"
printf '#!/bin/sh\nsleep 2\n' > "$T/opencode"; chmod +x "$T/opencode"
export PATH="$T/stub:$PATH" XDG_STATE_HOME=$T/state XDG_CONFIG_HOME=$T/config QWEN_OPENCODE=$T/opencode
export HOSAKA_URL=http://127.0.0.1:9  # never the real voice server, whose token is in the real home
export MATES_SESSIONS=$T/sessions  # a hand launch records entry 0 there (mates/hand.py), not in the real home
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
unset QWEN_GIT_RO QWEN_RUNTIME
export QWEN_SRC=$T  # run by hand, qwen mounts only a project under ~/src: here, under $T

mkrepo() { git init -q "$1" && echo hi > "$1/a.txt" && git -C "$1" add a.txt && git -C "$1" commit -qm init; }
mkrepo "$T/repo"; mkdir "$T/repo/sub"
git -C "$T/repo" worktree add -q -b wt "$T/wt"
mkrepo "$T/other"

fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }
# check <name> <condition string>: eval the condition. Capture $? into rc first; check cannot see it.
check() { local name=$1; shift; if eval "$*"; then ok "$name"; else bad "$name"; fi; }
in_() { local d=$1; shift; (cd "$d" && "$@"); }
