#!/bin/bash
# DAMMIT Start Script
# Activates venv, starts backend (port 8001), then the Vite dev server (3001).
# Ports are offset from FUK's (8000/3000) so both can run at once.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

usage() {
    cat <<'EOF'
Usage: ./start.sh [options]

  --lan                Listen on all interfaces so other devices can reach DAMMIT.
                       Off by default: DAMMIT has no login, and it serves your
                       sound library's files to anyone who can reach it.
  -h, --help           Show this help
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --lan)
            export DAMMIT_HOST="0.0.0.0"
            VITE_ARGS="--host"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Error: unknown option '$1'" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [ -n "${DAMMIT_HOST:-}" ]; then
    echo "→ LAN mode: DAMMIT reachable from other devices on this network (no login!)"
fi

PORT="${DAMMIT_PORT:-8001}"
export DAMMIT_PORT="$PORT"

# DAMMIT_VENV picks a different environment (matches setup.sh).
VENV_DIR="${DAMMIT_VENV:-venv}"
if [ -f "$SCRIPT_DIR/$VENV_DIR/bin/activate" ]; then
    echo "→ Activating virtual environment ($VENV_DIR)..."
    source "$SCRIPT_DIR/$VENV_DIR/bin/activate"
fi

# Backend first; a frontend started alongside it fills the terminal with vite
# proxy ECONNREFUSED errors until the port opens.
echo "→ Starting backend on :$PORT..."
python dammit/ui/dammit_web_server.py &
BACKEND_PID=$!
FRONTEND_PID=""

trap 'echo ""; echo "Shutting down..."; kill $FRONTEND_PID $BACKEND_PID 2>/dev/null; exit 0' INT TERM

until curl -fsS -o /dev/null "http://127.0.0.1:$PORT/health" 2>/dev/null; do
    if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
        echo "✗ Backend exited before it was ready — see the error above." >&2
        exit 1
    fi
    sleep 0.5
done

echo "→ Backend ready. Starting frontend..."
cd "$SCRIPT_DIR/dammit/ui"
if command -v bun &> /dev/null; then
    bun run dev -- ${VITE_ARGS:-} &
else
    npm run dev -- ${VITE_ARGS:-} &
fi
FRONTEND_PID=$!
cd "$SCRIPT_DIR"

# Stay attached to the backend; when it exits, take the frontend down too.
wait "$BACKEND_PID"
kill $FRONTEND_PID 2>/dev/null
