# shellcheck shell=bash
# shellcheck disable=SC2015  # `cond && ... || die`: the die on either failure is the point
# qwen serve / qwen attach; sourced by bin/qwen.
#
#   qwen serve [--port N]   OpenCode's headless server, sandboxed like the TUI (same config,
#                           same session folder, same hand worktree), on host 127.0.0.1:N
#                           (default 4096). The web page /oc reaches it through oc-tunnel.
#   qwen attach [args]      the TUI, sandboxed, attached to that server (default --continue):
#                           the TUI and the web page then share one live session.
#
# The server listens on its own loopback inside the sandbox (no network there). A relay inside
# (qwen-relay expose) puts it on $RUN/oc.sock; one outside (qwen-relay in) puts that socket on
# the host port, connecting without following links (Qwen can write $RUN). $STATE/serve.run
# holds "<run dir> <port>" while a server runs; attach binds that run dir read-only.
# Password: OPENCODE_SERVER_PASSWORD=... in $CONF/serve.env (mode 600), read by both.

QSERVE_PORT="" QATTACH_RUN="" QATTACH_PORT="" OCRELAY=""

serve_parse() {  # serve_parse <args...>: sets QSERVE_PORT
  QSERVE_PORT=4096
  case "${1:-}" in
    "") ;;
    --port) [[ ${2:-} =~ ^[0-9]{2,5}$ ]] || die "usage: qwen serve [--port N]"
      QSERVE_PORT=$2 ;;
    *) die "usage: qwen serve [--port N]" ;;
  esac
}

attach_find() {  # sets QATTACH_RUN and QATTACH_PORT from $STATE/serve.run, or dies
  local run port pid
  local none="no qwen serve is running"
  read -r run port < "$STATE/serve.run" 2>/dev/null || die "$none (start it: qwen serve)"
  case $run in "$STATE"/run.*) ;; *) die "bad $STATE/serve.run" ;; esac
  [[ $port =~ ^[0-9]+$ ]] && [ -d "$run" ] || die "$none (stale $STATE/serve.run)"
  pid=$(cat "$run.pid" 2>/dev/null) && kill -0 "$pid" 2>/dev/null \
    || die "$none (stale $STATE/serve.run)"
  QATTACH_RUN=$run QATTACH_PORT=$port
}

serve_env() {  # the server password, if set, into the sandbox env (both serve and attach)
  local f=$CONF/serve.env l
  [ -e "$f" ] || return 0
  [ ! -L "$f" ] && [ -f "$f" ] && [ "$(stat -c %a -- "$f")" = 600 ] \
    || die "$f must be a plain file, mode 600"
  l=$(grep -m1 '^OPENCODE_SERVER_PASSWORD=.' "$f") || return 0
  SANDBOX_ENV+=("$l")
}

serve_outside() {  # run_sandboxed, serve only: host 127.0.0.1:PORT -> $RUN/oc.sock
  python3 -I "$HERE/qwen-relay" in --sock "$RUN/oc.sock" --listen "127.0.0.1:$QSERVE_PORT" &
  OCRELAY=$!
  local _; for _ in $(seq 30); do
    (exec 3<>"/dev/tcp/127.0.0.1/$QSERVE_PORT") 2>/dev/null && break
    kill -0 "$OCRELAY" 2>/dev/null || die "port $QSERVE_PORT is taken on 127.0.0.1"
    sleep 0.1
  done
  printf '%s %s\n' "$RUN" "$QSERVE_PORT" > "$STATE/serve.run"
}

serve_args() {  # run_sandboxed: the bwrap arguments for serve or attach
  [ -z "$QSERVE_PORT" ] || A+=(--setenv QWEN_EXPOSE "$QSERVE_PORT")
  [ -z "$QATTACH_RUN" ] \
    || A+=(--ro-bind "$QATTACH_RUN" /run/qwen-serve --setenv QWEN_REACH "$QATTACH_PORT")
}

serve_cleanup() {  # from the EXIT trap
  [ -z "$OCRELAY" ] || kill "$OCRELAY" 2>/dev/null || true
  if [ -n "$OCRELAY" ] && [ -n "$RUN" ] \
    && [ "$(cut -d' ' -f1 "$STATE/serve.run" 2>/dev/null)" = "$RUN" ]; then
    rm -f -- "$STATE/serve.run"
  fi
  return 0
}
