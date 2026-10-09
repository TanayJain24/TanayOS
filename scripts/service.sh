#!/usr/bin/env bash
# Run TanayOS always-on with macOS LaunchAgents (starts at login, restarted if it dies).
#
#   scripts/service.sh install            write ~/Library/LaunchAgents/com.tanayos.{orchestrator,web}.plist and load them
#   scripts/service.sh uninstall          unload them and delete the plists
#   scripts/service.sh status             installed? loaded? pid? are 4200 / 4100 answering? (works without installing)
#   scripts/service.sh logs [orchestrator|web] [-f]   tail data/logs/*.log
#   scripts/service.sh --print [DIR]      print the plists to stdout (or write them into DIR) without installing
#
# Logs: data/logs/orchestrator.log, orchestrator.err.log, web.log, web.err.log
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AGENTS="$HOME/Library/LaunchAgents"
LOGS="$ROOT/data/logs"
DOMAIN="gui/$(id -u)"
LABELS=(com.tanayos.orchestrator com.tanayos.web)
API_URL="http://127.0.0.1:4200/api/health"
WEB_URL="http://127.0.0.1:4100/"

# PATH for the jobs: launchd starts with a bare PATH, so add Homebrew, Docker's CLI and wherever npm lives now.
NPM_BIN="$(command -v npm 2>/dev/null || true)"
NODE_DIR="${NPM_BIN:+$(dirname "$NPM_BIN")}"
JOB_PATH="/opt/homebrew/bin:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin:/usr/bin:/bin:/usr/sbin:/sbin"
case ":$JOB_PATH:" in *":$NODE_DIR:"*) ;; *) [ -n "$NODE_DIR" ] && JOB_PATH="$NODE_DIR:$JOB_PATH" ;; esac

xml() { local s="$1"; s="${s//&/&amp;}"; s="${s//</&lt;}"; s="${s//>/&gt;}"; printf '%s' "$s"; }

name_of() { echo "${1#com.tanayos.}"; }

# plist <label>
plist() {
  local label="$1" name workdir args
  name="$(name_of "$label")"
  case "$name" in
    orchestrator)
      workdir="$ROOT"
      args="    <string>$(xml "$ROOT/.venv/bin/python")</string>
    <string>-m</string>
    <string>tanayos_orchestrator</string>" ;;
    web)
      workdir="$ROOT/apps/web"
      args="    <string>/usr/bin/env</string>
    <string>npm</string>
    <string>run</string>
    <string>dev</string>" ;;
    *) echo "unknown service $name" >&2; return 1 ;;
  esac
  cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$label</string>
  <key>ProgramArguments</key>
  <array>
$args
  </array>
  <key>WorkingDirectory</key>
  <string>$(xml "$workdir")</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>$(xml "$JOB_PATH")</string>
    <key>PYTHONUNBUFFERED</key>
    <string>1</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>10</integer>
  <key>ProcessType</key>
  <string>Interactive</string>
  <key>StandardOutPath</key>
  <string>$(xml "$LOGS/$name.log")</string>
  <key>StandardErrorPath</key>
  <string>$(xml "$LOGS/$name.err.log")</string>
</dict>
</plist>
EOF
}

cmd_print() {
  local dir="${1:-}"
  if [ -z "$dir" ]; then
    for l in "${LABELS[@]}"; do plist "$l"; done
    return
  fi
  mkdir -p "$dir"
  for l in "${LABELS[@]}"; do
    plist "$l" >"$dir/$l.plist"
    plutil -lint "$dir/$l.plist"
  done
}

port_busy() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }

cmd_install() {
  [ -x "$ROOT/.venv/bin/python" ] || { echo "No .venv — run scripts/setup.sh first." >&2; exit 1; }
  [ -d "$ROOT/apps/web/node_modules" ] || { echo "No apps/web/node_modules — run scripts/setup.sh (or npm install in apps/web) first." >&2; exit 1; }
  [ -n "$NPM_BIN" ] || echo "⚠  npm not found on this shell's PATH; the web job relies on /opt/homebrew/bin or /usr/local/bin." >&2
  [ -f "$ROOT/.env" ] || cp "$ROOT/.env.example" "$ROOT/.env"
  mkdir -p "$AGENTS" "$LOGS"
  for l in "${LABELS[@]}"; do
    local name port f
    name="$(name_of "$l")"; port=$([ "$name" = orchestrator ] && echo 4200 || echo 4100)
    if port_busy "$port" && ! launchctl print "$DOMAIN/$l" >/dev/null 2>&1; then
      echo "⚠  Port $port is already in use (scripts/dev.sh still running?). Stop it, or $name will keep restarting until the port is free." >&2
    fi
    f="$AGENTS/$l.plist"
    plist "$l" >"$f.tmp"
    plutil -lint "$f.tmp" >/dev/null
    mv "$f.tmp" "$f"
    launchctl bootout "$DOMAIN/$l" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$f"
    launchctl enable "$DOMAIN/$l" 2>/dev/null || true
    echo "✓ installed $l → $f"
  done
  echo "Logs: $LOGS/{orchestrator,web}{,.err}.log   ·   scripts/service.sh status"
}

cmd_uninstall() {
  for l in "${LABELS[@]}"; do
    launchctl bootout "$DOMAIN/$l" 2>/dev/null && echo "✓ stopped $l" || echo "· $l was not loaded"
    rm -f "$AGENTS/$l.plist"
  done
}

probe() { curl -s -o /dev/null -m 2 -w '%{http_code}' "$1" 2>/dev/null || true; }

cmd_status() {
  for l in "${LABELS[@]}"; do
    local f="$AGENTS/$l.plist" info pid state code
    if [ -f "$f" ]; then
      if info="$(launchctl print "$DOMAIN/$l" 2>/dev/null)"; then
        pid="$(awk '/^\tpid = / {print $3; exit}' <<<"$info")"
        state="$(awk '/^\tstate = / {print $3; exit}' <<<"$info")"
        code="$(awk '/last exit code = / {print $NF; exit}' <<<"$info")"
        echo "$l: installed, loaded, state=${state:-?}${pid:+, pid=$pid}${code:+, last exit=$code}"
      else
        echo "$l: installed ($f) but not loaded"
      fi
    else
      echo "$l: not installed"
    fi
  done
  local a w
  a="$(probe "$API_URL")"; w="$(probe "$WEB_URL")"
  [ "$a" = 200 ] && echo "API  127.0.0.1:4200: up" || echo "API  127.0.0.1:4200: DOWN${a:+ (http $a)}"
  [ -n "$w" ] && [ "$w" != 000 ] && echo "Web  127.0.0.1:4100: up (http $w)" || echo "Web  127.0.0.1:4100: DOWN"
}

cmd_logs() {
  local which="" follow=""
  for a in "$@"; do
    case "$a" in
      -f|--follow) follow=1 ;;
      orchestrator|api) which=orchestrator ;;
      web) which=web ;;
      *) echo "usage: $0 logs [orchestrator|web] [-f]" >&2; exit 2 ;;
    esac
  done
  local files=()
  for n in ${which:-orchestrator web}; do
    for f in "$LOGS/$n.log" "$LOGS/$n.err.log"; do [ -f "$f" ] && files+=("$f"); done
  done
  [ ${#files[@]} -gt 0 ] || { echo "No logs yet in $LOGS (is the service installed?)"; exit 0; }
  if [ -n "$follow" ]; then tail -n 50 -F "${files[@]}"; else tail -n 50 "${files[@]}"; fi
}

case "${1:-}" in
  install) cmd_install ;;
  uninstall) cmd_uninstall ;;
  status) cmd_status ;;
  logs) shift; cmd_logs "$@" ;;
  --print|print) shift; cmd_print "${1:-}" ;;
  *) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
