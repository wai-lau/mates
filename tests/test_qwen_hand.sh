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
check "by hand: Qwen works in the hand worktree, not the checkout" '[ -d "$HW" ] && grep -qx "qwen: Qwen.s changes stay in $HW.*" "$T/hand.err"'
nsm=$(QWEN_ROOT=$T/repo in_ "$T/repo" "$QWEN" shell -c "$probe" 2>/dev/null)
check "mates (QWEN_ROOT), shell: no web, secrets as they are" \
  'grep -qx "web= proxy= relay=" <<<"$nsm" && ! grep -qx PROXY-LISTENING <<<"$nsm" && grep -qxF "env=[TOKEN=s3cret] key=[PRIVATE] example=[keep]" <<<"$nsm"'
nse=$(in_ "$T/repo" "$QWEN" exec -- bash -c "$probe" 2>/dev/null)
check "by hand, exec: no web" 'grep -q "^web= proxy= relay=1$" <<<"$nse" && ! grep -qx PROXY-LISTENING <<<"$nse"'
sth=$(in_ "$T/repo" "$QWEN" sandbox-test 2>/dev/null)
check "by hand, sandbox-test: home blocked, raw internet blocked, host loopback via proxy blocked" \
  'grep -qF "your home (~/.ssh): blocked" <<<"$sth" && grep -qF "internet 1.1.1.1:443: blocked" <<<"$sth" && grep -qF "host loopback via proxy: blocked" <<<"$sth"'
git -C "$T/repo" remote remove origin; rm -rf "$T/repo/.env" "$T/repo/.env.example" "$T/repo/sub/k"


[ $fail = 0 ] && echo "ALL PASS" || echo "SOME FAILED"
exit $fail
