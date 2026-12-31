# shellcheck shell=bash
# shellcheck disable=SC2015  # `cond && ... || die`: the die on either failure is the point
# Private Ollama server functions (find, start, stop); sourced by bin/qwen.

find_server() {
  local pid host
  for pid in $(pgrep -u "$(id -u)" -x ollama 2>/dev/null); do
    tr '\0' '\n' < "/proc/$pid/cmdline" 2>/dev/null | grep -qx serve || continue
    host=$(tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null | sed -n 's/^OLLAMA_HOST=//p')
    [ -n "$host" ] || continue
    host=${host#http://}
    curl -fsS -m 2 "http://$host/api/version" >/dev/null 2>&1 && { echo "$host"; return 0; }
  done
  return 1
}

# The coding model (Qwen4-35B-A3B, an MoE) keeps about 11 GB of its weights in RAM, so a new
# server refuses to start under QWEN_MIN_RAM_MB of available RAM (default 12288) rather than
# push other apps into swap (owner decision, 2026-12-11: switch with a load guard).
# QWEN_MEMINFO overrides /proc/meminfo for tests.
ram_ok() {
  local need=${QWEN_MIN_RAM_MB:-12288} avail
  avail=$(awk '/^MemAvailable:/{print int($2/1024)}' "${QWEN_MEMINFO:-/proc/meminfo}" 2>/dev/null)
  [ -n "$avail" ] || return 0  # unreadable: fail open
  [ "$avail" -ge "$need" ] && return 0
  echo "qwen: only ${avail} MB of RAM available, the model needs ${need} MB free; close an app" \
    "(qBittorrent, a browser) and try again, or set QWEN_MIN_RAM_MB to override" >&2
  return 1
}

# Find-or-start runs under flock on $STATE/server.lock, so `qwen warm` and a pane's qwen
# starting together wait for one server instead of each starting their own.
start_server() {
  local host lk
  exec {lk}>> "$STATE/server.lock"
  flock -w 120 "$lk" || die "another qwen held the server lock for 2 minutes ($STATE/server.lock)"
  if host=$(find_server); then exec {lk}>&-; echo "$host"; return; fi
  ram_ok || exit 1
  # Qwen takes the 5070 Ti from Charlie only; nicole (GTX 1660) keeps serving (bin/qwen-gpu-take,
  # which the model relay also runs before every chat request).
  # LLAMA_ARG_FIT_TARGET, MiB left free per card (5070 Ti first): 1536 keeps ~1.4 GB for the screens; 4096 on the 1660 for nicole (0.9 GB) and warrz's Whisper subtitles (int8, about 2.5 GB), owner decision 2026-12-01.
  mkdir -p "$STATE/locks"
  "$HERE/qwen-gpu-take"
  host=127.0.0.1:$(free_port)
  # mates/place.py saves the model's place in a conversation here before an unload and puts it
  # back after the next load. It holds what was said, so only its owner may read it.
  mkdir -p "$STATE/slot-saves"
  chmod 700 "$STATE/slot-saves"
  local -x LLAMA_ARG_SLOT_SAVE_PATH=$STATE/slot-saves
  OLLAMA_HOST=$host OLLAMA_MODELS=/usr/share/ollama/.ollama/models OLLAMA_NOPRUNE=1 \
  OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q4_0 OLLAMA_SCHED_SPREAD=1 LLAMA_ARG_FIT_TARGET=1536,4096 \
  OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_KEEP_ALIVE=60m \
    setsid nohup ollama serve >> "$STATE/serve.log" 2>&1 < /dev/null {lk}>&- &  # the server must not hold the lock
  # The server holds a GPU lock for as long as it lives (headless sends and `qwen warm` too), so
  # Charlie cannot load onto the 5070 Ti under a loaded model; hosaka drops it once the pid is gone.
  echo ollama-server > "$STATE/locks/$!"
  for _ in $(seq 60); do
    curl -fsS -m 2 "http://$host/api/version" >/dev/null 2>&1 && { exec {lk}>&-; echo "$host"; return; }
    sleep 0.5
  done
  die "server did not start (log: $STATE/serve.log)"
}

# Pids of live qwen sessions (a lock other than the server's own, its process still running):
# the server they talk to must not be stopped under them (a stop cut a running TUI's request,
# 2026-12-11).
live_sessions() {
  local f pid
  for f in "$STATE"/locks/*; do
    [ -f "$f" ] || continue
    pid=${f##*/}
    [ "$pid" = "$$" ] && continue
    [ "$(cat "$f" 2>/dev/null)" = ollama-server ] && continue
    kill -0 "$pid" 2>/dev/null && echo "$pid"
  done
  return 0
}

stop_server() {
  local pid live gone=()
  live=$(live_sessions | tr '\n' ' ')
  if [ -n "$live" ] && [ "${QWEN_STOP_ANYWAY:-}" != 1 ]; then
    die "not stopping: qwen sessions still use the server (pids ${live% });" \
      "close them first, or set QWEN_STOP_ANYWAY=1"
  fi
  local host
  if host=$(find_server); then python3 -I "$HERE/../mates/place.py" save "$host"; fi
  for pid in $(pgrep -u "$(id -u)" -x ollama 2>/dev/null); do
    tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null | grep -q '^OLLAMA_HOST=' && kill "$pid" \
      && rm -f -- "$STATE/locks/$pid" && gone+=("$pid") && echo "qwen: stopped server pid $pid"
  done
  # Its model leaves the 5070 Ti only when it has exited: Charlie does not fit beside it.
  for pid in "${gone[@]}"; do
    for _ in $(seq 100); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
  done
  # nicole stayed up beside Qwen: hosaka is only started when it is down, or asked to load Charlie
  # again when homo was the last mode asked for.
  if [ "$(systemctl --user is-active hosaka-server 2>/dev/null)" != active ]; then
    systemctl --user start hosaka-server 2>/dev/null && echo "qwen: hosaka TTS back up" || true
  elif [ "$(cat "$HOSAKA_STATE/gpu-mode" 2>/dev/null)" = homo ]; then
    "$HERE/qwen-gpu-take" back
  fi
}
