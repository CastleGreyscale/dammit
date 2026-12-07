#!/bin/sh
# DAMMIT installer for Linux.
#
#   curl -LsSf https://github.com/CastleGreyscale/dammit/releases/latest/download/install.sh | sh
#
# Deliberately thin: it gets uv, the release and the Python environment in
# place, adds a `dammit` command and a menu entry, then hands over to
# `dammit setup`, where all the real install logic lives (in Python, shared with
# Windows and the future desktop app). Re-running it updates DAMMIT.
#
# No root needed. Everything goes under your home folder:
#   ~/.local/share/cuss/apps/dammit/versions/<version>/   the app + its .venv
#   ~/.local/bin/dammit                                   launcher
#   ~/.config/cuss/, ~/.local/share/cuss/dammit/    settings, index, generations (kept on update)
#
# Environment overrides:
#   DAMMIT_VERSION=0.1.0     install this release instead of the latest
#   DAMMIT_CUDA=cu126        torch build for NVIDIA drivers older than 580 (default: auto)
#   CUSS_INSTALL_ROOT=... where versions live
#   DAMMIT_NO_SETUP=1        skip `dammit setup` at the end (CI, scripted installs)
#   DAMMIT_ARCHIVE_URL=...   install from this archive instead of a GitHub release (testing)
#   DAMMIT_NO_MODIFY_PATH=1  leave shell rc files alone (no PATH line for ~/.local/bin)

set -eu

REPO="CastleGreyscale/dammit"
INSTALLER_URL="https://github.com/$REPO/releases/latest/download/install.sh"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
ROOT="${CUSS_INSTALL_ROOT:-$DATA_HOME/cuss/apps/dammit}"
BIN_DIR="$HOME/.local/bin"

say()  { printf '%s\n' "$*"; }
step() { printf '\033[36m→\033[0m %s\n' "$*"; }
ok()   { printf '\033[32m✓\033[0m %s\n' "$*"; }
die()  { printf '\033[31m✗\033[0m %s\n' "$*" >&2; exit 1; }

# ── Platform ─────────────────────────────────────────────────────────────────
[ "$(uname -s)" = "Linux" ] || die "This installer is for Linux. On Windows use install.ps1."
[ "$(uname -m)" = "x86_64" ] || die "DAMMIT needs an x86_64 machine (an NVIDIA GPU for embedding and generation)."
command -v curl >/dev/null 2>&1 || die "curl is required."
command -v tar >/dev/null 2>&1 || die "tar is required."

# ── torch build ──────────────────────────────────────────────────────────────
# CUDA 13 wheels need driver 580+. Older drivers get the cu126 build; no GPU at
# all still installs (doctor will say what needs one).
if [ -z "${DAMMIT_CUDA:-}" ]; then
    DAMMIT_CUDA="cu132"
    if command -v nvidia-smi >/dev/null 2>&1; then
        driver=$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -n1 | cut -d. -f1)
        if [ -n "$driver" ] && [ "$driver" -lt 580 ] 2>/dev/null; then
            DAMMIT_CUDA="cu126"
            say "NVIDIA driver $driver is older than 580: using the CUDA 12.6 build."
        fi
    else
        say "nvidia-smi not found. Installing anyway; install the NVIDIA driver before embedding or generating."
    fi
fi
case "$DAMMIT_CUDA" in cu132|cu126) ;; *) die "DAMMIT_CUDA must be cu132 or cu126" ;; esac

# ── uv ───────────────────────────────────────────────────────────────────────
if command -v uv >/dev/null 2>&1; then
    UV="$(command -v uv)"
elif [ -x "$BIN_DIR/uv" ]; then
    UV="$BIN_DIR/uv"
else
    step "Installing uv (Python and package manager, astral.sh)"
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$BIN_DIR" sh >/dev/null
    UV="$BIN_DIR/uv"
fi
ok "uv: $("$UV" --version)"

# ── Release ──────────────────────────────────────────────────────────────────
if [ -n "${DAMMIT_ARCHIVE_URL:-}" ]; then
    URL="$DAMMIT_ARCHIVE_URL"   # testing: a local build (file:///.../dammit.tar.gz)
elif [ -n "${DAMMIT_VERSION:-}" ]; then
    URL="https://github.com/$REPO/releases/download/v${DAMMIT_VERSION#v}/dammit.tar.gz"
else
    URL="https://github.com/$REPO/releases/latest/download/dammit.tar.gz"
fi
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
step "Downloading DAMMIT"
curl -fL --progress-bar "$URL" -o "$TMP/dammit.tar.gz" || die "Download failed: $URL"
mkdir -p "$TMP/x"
tar -xzf "$TMP/dammit.tar.gz" -C "$TMP/x"
SRC="$TMP/x/dammit"
[ -f "$SRC/pyproject.toml" ] || die "Unexpected archive layout."
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/dammit/__init__.py")
[ -n "$VERSION" ] || die "Couldn't read the version from the archive."

DEST="$ROOT/versions/$VERSION"
mkdir -p "$ROOT/versions"
if [ -d "$DEST" ]; then
    # Same version again (a repair, or a re-test of a local build): take the
    # new files, but keep the built environment.
    ok "DAMMIT $VERSION is already installed; replacing its files, keeping its environment"
    [ -d "$DEST/.venv" ] && mv "$DEST/.venv" "$SRC/.venv"
    rm -rf "$DEST"
fi
mv "$SRC" "$DEST"

# ── Environment ──────────────────────────────────────────────────────────────
# uv fetches Python 3.12 itself if needed and hardlinks wheels from its cache,
# so a second version (or FUK) doesn't download torch again.
step "Building the Python environment (first install downloads ~6 GB of PyTorch/CUDA)"
(cd "$DEST" && "$UV" sync --frozen --extra "$DAMMIT_CUDA" --no-progress) \
    || die "Environment build failed. Re-run the installer; completed downloads are cached."
ok "Environment ready"

cat > "$DEST/.cuss-install.json" <<EOF
{"app": "dammit", "version": "$VERSION", "install_root": "$ROOT", "cuda_extra": "$DAMMIT_CUDA", "installer_url": "$INSTALLER_URL"}
EOF

# ── Launcher + menu entry ────────────────────────────────────────────────────
mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/dammit" <<EOF
#!/bin/sh
# Written by the DAMMIT installer. Points at the current version; updates rewrite it.
exec "$DEST/.venv/bin/dammit" "\$@"
EOF
chmod +x "$BIN_DIR/dammit"
printf '%s\n' "$VERSION" > "$ROOT/current"

APPS="$DATA_HOME/applications"
mkdir -p "$APPS"
# Icon copied out of the version folder so the menu entry survives updates.
cp "$DEST/dammit/assets/icon.png" "$ROOT/icon.png" 2>/dev/null || true
cat > "$APPS/dammit.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=DAMMIT
Comment=Sound library search, matching and generation (CUSS)
Exec=$BIN_DIR/dammit run
Terminal=true
Icon=$ROOT/icon.png
Categories=Audio;AudioVideo;
EOF
ok "Installed DAMMIT $VERSION — command: $BIN_DIR/dammit"

# Keep the previous version as a fallback; remove anything older.
ls -1t "$ROOT/versions" 2>/dev/null | tail -n +3 | while read -r old; do
    [ "$old" = "$VERSION" ] || rm -rf "$ROOT/versions/$old"
done

# Put ~/.local/bin on PATH for future shells. Many distros (Arch, Fedora's
# zsh, minimal installs) don't, and "command not found" right after an
# install is the worst first impression. Same approach as uv's installer:
# one guarded line per shell rc that exists. DAMMIT_NO_MODIFY_PATH=1 opts out.
ON_PATH=0
case ":$PATH:" in *":$BIN_DIR:"*) ON_PATH=1 ;; esac
if [ "$ON_PATH" = 0 ] && [ "${DAMMIT_NO_MODIFY_PATH:-0}" != "1" ]; then
    LINE="export PATH=\"$BIN_DIR:\$PATH\"  # added by the DAMMIT installer"
    for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
        [ -f "$rc" ] || continue
        grep -qF "$BIN_DIR" "$rc" 2>/dev/null || printf '\n%s\n' "$LINE" >> "$rc"
    done
    # bash reads ~/.bashrc only for interactive non-login shells; make sure
    # there's at least one file when the user has none of them yet.
    [ -f "$HOME/.bashrc" ] || [ -f "$HOME/.zshrc" ] || [ -f "$HOME/.profile" ] \
        || printf '%s\n' "$LINE" > "$HOME/.profile"
    FISH_CONF="${XDG_CONFIG_HOME:-$HOME/.config}/fish/conf.d"
    if command -v fish >/dev/null 2>&1; then
        mkdir -p "$FISH_CONF"
        printf 'fish_add_path -g %s  # added by the DAMMIT installer\n' "$BIN_DIR" > "$FISH_CONF/dammit.fish"
    fi
    say "Added $BIN_DIR to your PATH for new terminals. In this one, run:"
    say "  export PATH=\"$BIN_DIR:\$PATH\""
fi

# ── Setup ────────────────────────────────────────────────────────────────────
if [ "${DAMMIT_NO_SETUP:-0}" != "1" ]; then
    # Under `curl | sh` stdin is this script, so prompts read from the terminal.
    if [ -t 1 ] && [ -r /dev/tty ]; then
        "$BIN_DIR/dammit" setup </dev/tty
    else
        "$BIN_DIR/dammit" setup --yes
    fi
fi
