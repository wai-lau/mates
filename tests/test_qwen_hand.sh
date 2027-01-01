#!/usr/bin/env bash
# bin/qwen run by hand: only a git repo under ~/src is mounted, Qwen works in the hand worktree
# (mates/hand.py) with the web through the egress proxy, and mates and exec stay offline.
#   bash tests/test_qwen_hand.sh
# shellcheck disable=SC2034  # variables read inside check '...' strings, which eval runs
# shellcheck source-path=SCRIPTDIR source=qwen-test-setup.sh
. "$(dirname "$0")/qwen-test-setup.sh"
HW=$T/repo/.claude/worktrees/mates-qwen-0

# --- run by hand: only a git repo under ~/src (owner rule, 2026-11-18: only git repos under ~/src;
# otherwise refusing is correct; qwen should not be running in ~/src directly, only in subfolders
# that are git repos) ---------------------------------------------------------------------------
mkdir -p "$T/plain/deep"; echo x > "$T/plain/deep/f.txt"
( cd "$T/plain/deep" && "$QWEN" exec -- true ) 2>"$T/plain.err"; rc=$?
check "by hand, a folder under ~/src in no repo: refused" '[ "$rc" != 0 ] && grep -q "run qwen inside a git repo under" "$T/plain.err"'
( cd "$T/repo/sub" && "$QWEN" exec -- cat ../a.txt ) > "$T/sub.out" 2>&1; rc=$?
check "by hand, a subfolder of a repo under ~/src: the repo is mounted" '[ "$rc" = 0 ] && grep -qx hi "$T/sub.out"'
( cd "$T" && "$QWEN" exec -- true ) 2>"$T/src.err"; rc=$?
check "by hand, ~/src itself: refused" '[ "$rc" != 0 ] && grep -q "run qwen from a project under" "$T/src.err"'
O=$(mktemp -d); mkrepo "$O/r"
( cd "$O/r" && "$QWEN" exec -- true ) 2>"$T/out.err"; rc=$?; rm -rf "$O"
check "by hand, a repo outside ~/src: refused" '[ "$rc" != 0 ] && grep -q "run qwen from a project under" "$T/out.err"'
H2=$T/h2; mkrepo "$H2"; mkdir -p "$H2/src/proj"; mkrepo "$H2/src/repo"
( cd "$H2/src/proj" && HOME=$H2 QWEN_SRC=$H2/src "$QWEN" exec -- true ) 2>"$T/h2.err"; rc=$?
check "by hand, a folder in ~/src with no repo, \$HOME a repo: refused, \$HOME never found" \
  '[ "$rc" != 0 ] && grep -q "run qwen inside a git repo under" "$T/h2.err"'
( cd "$H2/src/repo" && HOME=$H2 QWEN_SRC=$H2/src "$QWEN" exec -- cat a.txt ) > "$T/h2.out" 2>&1; rc=$?
check "by hand, a repo in ~/src, \$HOME a repo: mounted" '[ "$rc" = 0 ] && grep -qx hi "$T/h2.out"'
( cd "$H2" && HOME=$H2 QWEN_SRC=$H2/src "$QWEN" exec -- true ) 2>/dev/null; rc=$?
check "by hand, \$HOME itself: refused" '[ "$rc" != 0 ]'

# --- run by hand: the web (owner rule, 2026-11-18: a Qwen she starts on her own gets network access),
# through the egress proxy only; mates (QWEN_ROOT) and exec stay offline --------------
hostnet=$(readlink /proc/self/ns/net)
echo 'TOKEN=s3cret' > "$T/repo/.env"; mkdir -p "$T/repo/sub/k"; echo 'PRIVATE' > "$T/repo/sub/k/id_ed25519"
echo 'keep' > "$T/repo/.env.example"
git -C "$T/repo" remote add origin https://user:tok3n@example.com/r.git
# By hand, Qwen sees a fresh copy of the commit (mates/hand.py): commit the secret-looking files
# so the copy has them to mask; start that copy fresh (the stub runs above left files in it).
git -C "$T/repo" worktree remove --force "$HW" 2>/dev/null || rm -rf "$HW"
git -C "$T/repo" add -f .env .env.example sub/k/id_ed25519 && git -C "$T/repo" -c user.name=t -c user.email=t@t commit -qm secrets
probe='readlink /proc/self/ns/net; echo "web=${QWEN_WEB:-} proxy=${HTTPS_PROXY:-} relay=${QWEN_NO_RELAY:-}"
  (exec 3<>/dev/tcp/127.0.0.1/3128) 2>/dev/null && echo PROXY-LISTENING
  (exec 3<>/dev/tcp/127.0.0.1/11434) 2>/dev/null && echo MODEL-LISTENING
  echo "env=[$(cat .env)] key=[$(cat sub/k/id_ed25519)] example=[$(cat .env.example)]"
  git config --get remote.origin.url'
nsby=$(in_ "$T/repo" "$QWEN" shell -c "$probe" 2>"$T/hand.err")
check "by hand, shell: still its own network (not the host's)" '[ -n "$nsby" ] && ! grep -qxF "$hostnet" <<<"$nsby"'
check "by hand, shell: the web proxy on 3128, the model relay on 11434" \
  'grep -qx "web=1 proxy=http://127.0.0.1:3128 relay=" <<<"$nsby" && grep -qx PROXY-LISTENING <<<"$nsby" && grep -qx MODEL-LISTENING <<<"$nsby"'
check "by hand, shell: .env and key files read empty, .env.example kept" 'grep -qxF "env=[] key=[] example=[keep]" <<<"$nsby"'
check "by hand, shell: git remote credentials blanked" 'grep -qx "https://example.com/r.git" <<<"$nsby"'
check "by hand: the .env on disk is untouched" 'grep -qx TOKEN=s3cret "$T/repo/.env"'
check "by hand: each launch is logged in web.log" 'grep -q "^== .* $HW$" "$T/state/qwen/web.log"'
in_ "$T/repo" "$QWEN" shell -c 'sleep 4' >/dev/null 2>&1 & hold=$!
for _ in $(seq 40); do
  relay=$(/usr/bin/pgrep -f "qwen-relay out .*--slots $T/state/qwen/slots" | head -1)
  [ -n "$relay" ] && break; sleep 0.1
done
relay_err=$(readlink "/proc/$relay/fd/2" 2>/dev/null); wait "$hold"
check "the model relay writes to relay.log, never over OpenCode's screen" \
  '[ "$relay_err" = "$T/state/qwen/relay.log" ]'
check "by hand: Qwen works in the hand worktree, not the checkout" '[ -d "$HW" ] && grep -qx "qwen: Qwen.s changes stay in $HW.*" "$T/hand.err"'
in_ "$T/repo" "$QWEN" shell -c 'echo "need data/" >> /run/qwen/requests.md' >/dev/null 2>&1
# cli before leadrequests: the two import each other
reqf=$(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import cli, leadrequests
print(leadrequests.path(sys.argv[2]))' "$HERE/mates" "$T/repo")
check "by hand: a request reaches the file the lead reads (named after the checkout)" \
  'grep -qx "need data/" "$reqf"'
nsm=$(QWEN_ROOT=$T/repo in_ "$T/repo" "$QWEN" shell -c "$probe" 2>/dev/null)
check "mates (QWEN_ROOT), shell: no web, secrets as they are" \
  'grep -qx "web= proxy= relay=" <<<"$nsm" && ! grep -qx PROXY-LISTENING <<<"$nsm" && grep -qxF "env=[TOKEN=s3cret] key=[PRIVATE] example=[keep]" <<<"$nsm"'
nse=$(in_ "$T/repo" "$QWEN" exec -- bash -c "$probe" 2>/dev/null)
check "by hand, exec: no web" 'grep -q "^web= proxy= relay=1$" <<<"$nse" && ! grep -qx PROXY-LISTENING <<<"$nse"'
sth=$(in_ "$T/repo" "$QWEN" sandbox-test 2>/dev/null)
check "by hand, sandbox-test: home blocked, raw internet blocked, host loopback via proxy blocked" \
  'grep -qF "your home (~/.ssh): blocked" <<<"$sth" && grep -qF "internet 1.1.1.1:443: blocked" <<<"$sth" && grep -qF "host loopback via proxy: blocked" <<<"$sth"'
git -C "$T/repo" remote remove origin; rm -rf "$T/repo/.env" "$T/repo/.env.example" "$T/repo/sub/k"

# --- run by hand: the copy holds only committed files, so the checkout's tool folders and kept
# folders without secret-looking files are bound in read-only (Qwen has the web; that code runs as
# the owner later); data folders and a kept folder holding a token.json stay out ----------------
git -C "$T/repo" worktree remove --force "$HW" 2>/dev/null || rm -rf "$HW"
printf '.venv/\ndata/\nkept/\nkept-secret/\nsub/node_modules/\n' > "$T/repo/.gitignore"
git -C "$T/repo" add .gitignore && git -C "$T/repo" commit -qm ignore
python3 -m venv --without-pip "$T/repo/.venv"
mkdir -p "$T/repo/data" "$T/repo/kept" "$T/repo/kept-secret" "$T/repo/sub/node_modules/pkg"
echo private > "$T/repo/data/log.ndjson"; echo notes > "$T/repo/kept/notes.txt"
echo tok > "$T/repo/kept-secret/token.json"; echo mod > "$T/repo/sub/node_modules/pkg/index.js"
echo cert > "$T/repo/.venv/ca.pem"
printf '%s\n' "$T/repo/kept" "$T/repo/kept-secret" > "$T/config/qwen/keep"
probe='.venv/bin/python -c "print(\"venv-runs\")"; echo "mod=[$(cat sub/node_modules/pkg/index.js)] pem=[$(cat .venv/ca.pem)]"
  touch .venv/probe 2>/dev/null && echo VENV-WRITABLE; touch sub/node_modules/probe 2>/dev/null && echo MOD-WRITABLE
  echo "kept=[$(cat kept/notes.txt 2>/dev/null)] secret=[$(ls -A kept-secret 2>/dev/null)] data=[$(ls -A data 2>/dev/null)]"
  touch kept/probe 2>/dev/null && echo KEPT-WRITABLE'
out=$(in_ "$T/repo" "$QWEN" shell -c "$probe" 2>"$T/bind.err")
check "by hand, copy: the checkout's .venv is there and its python runs" 'grep -qx venv-runs <<<"$out"'
check "by hand, copy: node_modules is there, a .pem in a tool folder reads empty" 'grep -qxF "mod=[mod] pem=[]" <<<"$out"'
check "by hand, copy: tool folders are there and read-only" 'grep -qx venv-runs <<<"$out" && ! grep -q WRITABLE <<<"$out" && [ ! -e "$T/repo/.venv/probe" ] && [ ! -e "$T/repo/sub/node_modules/probe" ]'
check "by hand, copy: a kept folder is there; one with a token.json and a data folder are not" \
  'grep -qxF "kept=[notes] secret=[] data=[]" <<<"$out" && grep -q "kept-secret/ is on the keep list but holds secret-looking files" "$T/bind.err"'
check "by hand, copy: the checkout's files are untouched" '[ ! -e "$T/repo/kept/probe" ] && grep -qx cert "$T/repo/.venv/ca.pem"'
ln -s "$T/repo/kept" "$T/repo/kept-link"; echo kept-link >> "$T/repo/.gitignore"; echo "$T/repo/kept-link" >> "$T/config/qwen/keep"
mv "$T/repo/sub/node_modules" "$T/nm"; ln -s "$T/nm" "$T/repo/sub/node_modules"
out=$(in_ "$T/repo" "$QWEN" shell -c 'ls -A kept-link sub/node_modules 2>&1; echo end' 2>/dev/null)
check "by hand, copy: a link in the checkout is never bound" '! grep -qx -e notes.txt -e pkg <<<"$out" && grep -qx end <<<"$out"'
rm -rf "$T/repo/.venv" "$T/repo/data" "$T/repo/kept" "$T/repo/kept-secret" "$T/repo/kept-link" "$T/repo/sub/node_modules" "$T/nm" "$T/config/qwen/keep"

# --- by hand, a bare qwen resumes the repo's last session (owner rule, 2026-12-11) ---------------
# The stub OpenCode records its arguments in the hand worktree (the sandbox's /tmp is private).
cp "$T/opencode" "$T/opencode.orig"
printf '#!/bin/sh\necho "args:$*" > .oc-args\n' > "$T/opencode"
( cd "$T/repo" && "$QWEN" ) >/dev/null 2>"$T/tui.err" < /dev/null
check "by hand, bare qwen: OpenCode gets --continue" 'grep -qx "args:--continue" "$HW/.oc-args"'
rm -f "$HW/.oc-args"
( cd "$T/repo" && "$QWEN" -s ses_abc ) >/dev/null 2>>"$T/tui.err" < /dev/null
check "by hand, qwen -s ID: passed as given, no --continue" \
  'grep -qx "args:-s ses_abc" "$HW/.oc-args"'
rm -f "$HW/.oc-args"; mv "$T/opencode.orig" "$T/opencode"


[ $fail = 0 ] && echo "ALL PASS" || echo "SOME FAILED"
exit $fail
