#!/bin/bash
# DAMMIT setup for a git checkout — contributors.
# Everyone else: the one-line installer (install/install.sh, install/install.ps1).
#
# What this does (the 450-line version it replaces did the same by hand):
#   1. uv (installed to ~/.local/bin if missing)
#   2. `dammit vendor sync`   pinned trees + patches (dammit/vendor_manifest.toml):
#                             DiffSynth-Studio (FUK's pin) and cuss
#   3. `uv sync --frozen`     the exact locked environment (uv.lock), CUDA torch
#   4. `dammit setup`         configs from dammit/config_templates/, models folder
#   5. frontend packages for `dammit dev`
#
# Environment:
#   DAMMIT_VENV=venv          environment folder (default: venv, as before)
#   DAMMIT_CUDA=cu126         torch build for drivers < 580 (DAMMIT_TORCH_INDEX also accepted)
# Extra arguments go to `dammit setup` (e.g. --models-dir /data/models).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
REPO="$PWD"

VENV="${DAMMIT_VENV:-venv}"
case "$VENV" in /*) ;; *) VENV="$REPO/$VENV" ;; esac
CUDA="${DAMMIT_CUDA:-${DAMMIT_TORCH_INDEX:-cu132}}"
case "$CUDA" in cu132|cu126) ;; *) echo "DAMMIT_CUDA must be cu132 or cu126 (got $CUDA)" >&2; exit 1 ;; esac
command -v nvidia-smi >/dev/null 2>&1 || echo "⚠  nvidia-smi not found — embedding and generation need an NVIDIA GPU."

# 1. uv
if command -v uv >/dev/null 2>&1; then UV="$(command -v uv)"
elif [ -x "$HOME/.local/bin/uv" ]; then UV="$HOME/.local/bin/uv"
else
    echo "→ Installing uv (astral.sh)"
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$HOME/.local/bin" sh >/dev/null
    UV="$HOME/.local/bin/uv"
fi

# 2. Vendor trees. The vendor command is stdlib-only: it fetches cuss itself.
"$UV" run --no-project --python 3.12 python -m dammit.cli vendor sync

# 3. Environment. uv makes the venv match uv.lock exactly — packages installed
# into it by hand are removed. A venv built by the old pip-based setup.sh is
# converted in place.
if [ -f "$VENV/pyvenv.cfg" ] && ! grep -q '^uv = ' "$VENV/pyvenv.cfg"; then
    echo "→ ${VENV#$REPO/} was built by pip; uv will now make it match uv.lock exactly"
    echo "  (hand-installed extras are removed)."
fi
UV_PROJECT_ENVIRONMENT="$VENV" "$UV" sync --frozen --extra "$CUDA" --extra dev

# 4. Configs. A checkout keeps them in-repo (dammit/config, dammit/ui/data). A
# symlinked dammit/config (the private dammitData repo) is used as-is.
[ -e dammit/config ] || mkdir -p dammit/config
[ -e dammit/ui/data ] || mkdir -p dammit/ui/data
DAMMIT_CONFIG_DIR="${DAMMIT_CONFIG_DIR:-$REPO/dammit/config}" \
DAMMIT_DATA_DIR="${DAMMIT_DATA_DIR:-$REPO/dammit/ui/data}" \
    "$VENV/bin/dammit" setup "$@"

# 5. Frontend packages (for `dammit dev`; `dammit run` uses the built UI).
if command -v bun >/dev/null 2>&1; then (cd dammit/ui && bun install)
elif command -v npm >/dev/null 2>&1; then (cd dammit/ui && npm install)
else echo "⚠  bun/npm not found — needed only for \`dammit dev\` and building the UI."
fi

echo ""
echo "Done. Start DAMMIT with:  ${VENV#$REPO/}/bin/dammit dev   (or ./start.sh)"
