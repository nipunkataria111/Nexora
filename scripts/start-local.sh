#!/usr/bin/env bash
# macOS version of start-local.ps1.
# Starts the backend API, the worker (it executes workflow runs) and the frontend, each in its own
# Terminal window. Close a window (or press Ctrl+C in it) to stop it.
#   bash scripts/start-local.sh
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
backend="$root/backend"
frontend="$root/frontend"

# True when this project's own server already listens there. Any other program on the port stops the script.
# (Microsoft sign-in only returns to http://localhost:5173, so the frontend needs that port.)
already_running() {
    local port="$1" marker="$2" pid command
    pid="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | head -n 1 || true)"
    [ -z "$pid" ] && return 1
    command="$(ps -o command= -p "$pid" 2>/dev/null || true)"
    # Vite runs from frontend/node_modules, so check the working directory too.
    local cwd
    cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' || true)"
    if printf '%s\n%s\n' "$command" "$cwd" | grep -qE -- "$marker"; then
        echo "Port $port: already running, left as it is."
        return 0
    fi
    echo "Port $port is used by another program: $command" >&2
    echo "Stop it, then run this script again." >&2
    exit 1
}

escape_regex() { printf '%s' "$1" | sed 's/[][\.*^$+?(){}|/]/\\&/g'; }

if grep -q "^AUTH_MODE=local-dev" "$backend/.env"; then frontend_script="dev:demo"; else frontend_script="dev:local"; fi

api_running=false; frontend_running=false; worker_running=false
already_running 8000 'nexus\.(api\.main|composition)' && api_running=true
already_running 5173 "$(escape_regex "$frontend")" && frontend_running=true
# The worker listens on no port, so it is found by its command line.
if pgrep -f -- '-m nexus\.worker' >/dev/null 2>&1; then
    worker_running=true
    echo "Worker: already running, left as it is."
fi

if [ ! -d "$frontend/node_modules" ]; then
    (cd "$frontend" && npm ci)
fi

start_window() {
    local title="$1" folder="$2" command="$3"
    local script="printf '\\\\033]0;$title\\\\007'; cd '$folder' && $command"
    osascript -e "tell application \"Terminal\" to do script \"$script\"" >/dev/null
}

if ! $api_running; then
    start_window "NEXORA API" "$backend" "uv run --frozen uvicorn --factory nexus.composition:create_app --host 127.0.0.1 --port 8000"
fi
if ! $worker_running; then
    start_window "NEXORA worker" "$backend" "uv run --frozen python -m nexus.worker"
fi
if ! $frontend_running; then
    start_window "NEXORA frontend" "$frontend" "npm run $frontend_script"
fi

echo "Starting. Open http://localhost:5173 once the frontend window says it is ready."
echo "API documentation: http://localhost:8000/api/v1/docs"
