#!/bin/bash
# Deprecated: use `dammit dev` (contributors) or `dammit run` (everyone else).
# Kept for one release so existing habits and docs keep working. Same flag:
#   ./start.sh [--lan]
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"
VENV_DIR="${DAMMIT_VENV:-venv}"
[ -x "$VENV_DIR/bin/python" ] || VENV_DIR=".venv"
[ -x "$VENV_DIR/bin/python" ] || { echo "No environment found. Run ./setup.sh first." >&2; exit 1; }

case "${1:-}" in -h|--help) exec "$VENV_DIR/bin/python" -m dammit.cli dev --help ;; esac
echo "→ start.sh now runs \`dammit dev\` (backend + Vite). For the built UI on one port: \`dammit run\`."
exec "$VENV_DIR/bin/python" -m dammit.cli dev "$@"
