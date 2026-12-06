#!/bin/bash
set -e

echo "============================================"
echo "DAMMIT: Diffusion Audio Matching, Mixing & Indexing Toolkit"
echo "Installation Script"
echo "============================================"
echo ""

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if command -v nvidia-smi &> /dev/null; then
    echo "✓ NVIDIA GPU detected"
else
    echo "⚠  Warning: nvidia-smi not found. CLAP embedding will run on CPU (slow)."
fi

# ── Virtual Environment (Python 3.12 required) ───────────────────────────────
echo ""
echo "[0/5] Setting up virtual environment..."

# DAMMIT_VENV builds a second environment beside an existing one, e.g.
#   DAMMIT_VENV=venv-cu130 ./setup.sh
VENV_DIR="${DAMMIT_VENV:-venv}"
PY_REQUIRED="3.12"
PYTHON_BIN=""

for candidate in "python$PY_REQUIRED" python3; do
    if command -v "$candidate" &> /dev/null; then
        VER=$("$candidate" -c "import sys; print('%d.%d' % sys.version_info[:2])")
        if [ "$VER" = "$PY_REQUIRED" ]; then
            PYTHON_BIN="$candidate"
            break
        fi
    fi
done

# No system 3.12: uv can fetch a standalone build without touching the system.
if [ -z "$PYTHON_BIN" ] && command -v uv &> /dev/null; then
    echo "  → No system Python $PY_REQUIRED; fetching one with uv..."
    uv python install "$PY_REQUIRED"
    PYTHON_BIN="$(uv python find "$PY_REQUIRED")"
fi

if [ -z "$PYTHON_BIN" ]; then
    echo ""
    echo "  ✗ Error: Python $PY_REQUIRED is required but was not found."
    echo "    Easiest:          curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "                      then re-run this script (uv fetches Python $PY_REQUIRED)"
    exit 1
fi

echo "  ✓ Found Python $PY_REQUIRED: $(command -v "$PYTHON_BIN" || echo "$PYTHON_BIN")"

if [ ! -d "$VENV_DIR" ]; then
    echo "  → Creating virtual environment at ./$VENV_DIR ..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
else
    VENV_VER=$("$VENV_DIR/bin/python" -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>/dev/null || echo "unknown")
    if [ "$VENV_VER" != "$PY_REQUIRED" ]; then
        # Never delete it: it may be the only working environment on this box.
        echo "  ✗ ./$VENV_DIR is Python $VENV_VER, but DAMMIT needs $PY_REQUIRED."
        echo "    Move it aside and re-run, or: DAMMIT_VENV=venv312 ./setup.sh"
        exit 1
    fi
    echo "  ✓ Virtual environment already exists (Python $PY_REQUIRED)"
fi

source "$VENV_DIR/bin/activate"
echo "  ✓ Using Python: $(python --version) at $(which python)"
pip install --quiet --upgrade pip wheel setuptools

# ── PyTorch (CUDA) ────────────────────────────────────────────────────────────
# PyPI only hosts CPU-only torch wheels. CUDA builds must come from PyTorch's
# own index, and must be installed before `pip install -e .` so pip doesn't
# replace them. Versions match FUK's active venv (see pyproject.toml).
echo ""
echo "[1/5] Installing PyTorch (CUDA)..."

# The wheel index follows the *driver*, not nvcc. cu13x needs a CUDA 13
# driver (>= 580). Older drivers:  DAMMIT_TORCH_INDEX=cu126 ./setup.sh
TORCH_VERSION="2.13.0"
TORCHAUDIO_VERSION="2.11.1"
CUDA_INDEX="${DAMMIT_TORCH_INDEX:-cu132}"

echo "  → torch $TORCH_VERSION from https://download.pytorch.org/whl/$CUDA_INDEX"
pip install "torch==$TORCH_VERSION" "torchaudio==$TORCHAUDIO_VERSION" \
    --index-url "https://download.pytorch.org/whl/$CUDA_INDEX"
echo "  ✓ PyTorch: $(python -c 'import torch; print(torch.__version__)')"
echo "  ✓ CUDA available: $(python -c 'import torch; print(torch.cuda.is_available())')"

# ── Core DAMMIT ───────────────────────────────────────────────────────────────
echo ""
echo "[2/5] Installing DAMMIT..."
# --no-deps first so pip resolves our already-installed CUDA torch rather than
# re-pulling CPU-only wheels from PyPI.
pip install -e . --no-deps
pip install -e ".[dev]"

# ── Vendor: DiffSynth-Studio ──────────────────────────────────────────────────
# Same pinned commit and patch set as FUK, so a pipeline proven in one works in
# the other. Only needed from M2 (Generate tab); indexing and search do not
# import it. DAMMIT_SKIP_DIFFSYNTH=1 skips this step.
echo ""
echo "[3/5] Vendor dependencies..."
mkdir -p dammit/vendor

DIFFSYNTH_SHA=acf2ad29c65f436633f57beec1caaa1296760331   # 2.1.9, same as FUK

# clone_pinned <dir-name> <url> <sha> [extra git-clone args...]
# Clones at the pinned commit. An existing directory is left alone, but a
# mismatched HEAD is reported loudly — a stale vendor tree produces bugs that
# look like DAMMIT bugs.
clone_pinned() {
    local name="$1" url="$2" sha="$3"
    shift 3
    local dir="dammit/vendor/$name"

    if [ ! -d "$dir" ]; then
        echo "  → Cloning $name @ ${sha:0:8}..."
        git clone "$@" "$url" "$dir"
        git -C "$dir" checkout --quiet --detach "$sha"
        return 0
    fi

    local current
    current="$(git -C "$dir" rev-parse HEAD 2>/dev/null || echo unknown)"
    if [ "$current" = "$sha" ]; then
        echo "  ✓ $name already at pinned ${sha:0:8}"
    else
        echo "  ⚠ $name is at ${current:0:8} but the pin is ${sha:0:8}"
        echo "    Leaving it untouched. To adopt the pin (discards local edits):"
        echo "      git -C $dir fetch origin $sha && git -C $dir checkout --detach $sha"
    fi
    return 1
}

if [ "${DAMMIT_SKIP_DIFFSYNTH:-0}" = "1" ]; then
    echo "  → DAMMIT_SKIP_DIFFSYNTH=1, skipping DiffSynth-Studio"
else
    # DAMMIT_DIFFSYNTH_URL can point at a local clone (e.g. FUK's vendor tree)
    # to avoid a network fetch: the pinned commit just has to exist in it.
    DIFFSYNTH_URL="${DAMMIT_DIFFSYNTH_URL:-https://github.com/modelscope/DiffSynth-Studio.git}"
    if clone_pinned DiffSynth-Studio "$DIFFSYNTH_URL" "$DIFFSYNTH_SHA"; then
        echo "  → Applying patches to DiffSynth-Studio (see dammit/vendor/patches/README.md)..."
        for patch in "$SCRIPT_DIR"/dammit/vendor/patches/0*.patch; do
            [ -e "$patch" ] || continue
            if git -C dammit/vendor/DiffSynth-Studio apply "$patch"; then
                echo "    ✓ $(basename "$patch")"
            else
                echo "    ✗ FAILED to apply $(basename "$patch")"
                exit 1
            fi
        done
    fi
    # Re-state the numpy ceiling: pip resolves one command at a time, so
    # DiffSynth's unpinned deps would otherwise pull numpy 2.x over our pin.
    pip install -e ./dammit/vendor/DiffSynth-Studio "numpy>=1.26.0,<2.0.0"
fi

# ── Configuration ─────────────────────────────────────────────────────────────
echo ""
echo "[4/5] Setting up configuration files..."

# dammit/config and dammit/ui/data are symlinks into the private dammitData
# repo on a development machine. On a fresh clone without it, they are plain
# directories.
for d in dammit/config dammit/ui/data; do
    if [ ! -e "$d" ]; then
        mkdir -p "$d"
        echo "  → Created $d (no dammitData symlink found)"
    fi
done

# Templates are rewritten on every run: they are the canonical reference for
# which keys exist. Live configs are only created when missing.
cat > dammit/config/defaults.json.template << 'EOL'
{
  "_comment": "DAMMIT defaults. Copy of defaults.json.template made by setup.sh; edit freely. Keys starting with _ are comments.",

  "models_root": "",
  "_models_root_comment": "Shared model store. Point at FUK's models_root to share DiffSynth weights; CLAP downloads into <models_root>/laion/<name>.",

  "library_roots": [],
  "_library_roots_comment": "List of {\"path\": \"/mnt/sfx/BOOM\", \"label\": \"BOOM\"}. Also editable from the Library tab. A root whose path is missing is marked offline; its rows are kept.",

  "index_dir": "",
  "_index_dir_comment": "Catalog DB, embedding shards and waveform caches. Empty = dammit/ui/data/index. Put it on fast local storage.",

  "index": {
    "extensions": [".wav", ".wave", ".bwf", ".aif", ".aiff", ".aifc", ".flac", ".mp3", ".ogg"],
    "skip_hidden": true,
    "scan_workers": 8,
    "quick_hash_bytes": 65536
  },

  "embed": {
    "model_id": "laion/larger_clap_general",
    "window_s": 10.0,
    "hop_s": 5.0,
    "max_windows": 12,
    "_max_windows_comment": "Files longer than (max_windows-1)*hop+window get max_windows windows spread evenly across them.",
    "batch_windows": 64,
    "decode_workers": 6,
    "shard_files": 500,
    "device": "auto",
    "dtype": "fp16"
  },

  "search": {
    "default_limit": 200,
    "rrf_k": 60,
    "text_template": "This is a sound of {}",
    "text_length_penalty": 0.03
  },

  "match": {
    "source_roots": ["/home/brad/ai/fuk/fuk/cache"],
    "_source_roots_comment": "Folders scanned for AV generations to match: generated.wav sidecars (preferred) and videos. Silent videos are offered for their bed alone. FUK's metadata.json prompt is read when present.",
    "sessions_dir": "",
    "max_seconds": 300,
    "candidates": 8,
    "tail_s": 1.5,
    "generate_model": "ltx25_audio",
    "generate_strength": 0.45,
    "silent_bed_lufs": -30.0,
    "_silent_bed_lufs_comment": "A silent source has no floor to level a swapped bed against, so the bed is levelled to this integrated loudness instead."
  },

  "describe": {
    "_comment": "Spot a shot's bed from its picture with a vision-language model on an external Ollama server (the same one FUK uses). keep_alive=0: the model leaves VRAM after each answer.",
    "enabled": true,
    "auto": true,
    "_auto_comment": "Describe on analyse when the source is silent or has no FUK prompt. The Match tab can always describe on demand.",
    "ollama_host": "http://localhost:11434",
    "_ollama_host_comment": "The OLLAMA_HOST environment variable wins, as in FUK.",
    "model": "qwen3-vl:8b",
    "frames": 6,
    "max_size": 512,
    "timeout_s": 120,
    "max_tokens": 4096,
    "_max_tokens_comment": "Hard cap on reasoning + reply. qwen3-vl always thinks first (~1,600 tokens on a real shot); on a featureless picture the thinking can otherwise run until the timeout."
  },

  "generate": {
    "outputs_dir": "",
    "_outputs_dir_comment": "Where generations are written (one folder each: audio.wav + metadata.json). Empty = dammit/ui/data/generations.",
    "vram": {
      "preset": "low",
      "_preset_comment": "none | low (CPU offload, bf16) | fp8 (CPU offload, fp8 denoiser weights) | disk. LTX-2.5's DiT is 42 GB, so 'none' does not fit a 24 GB card.",
      "buffer_gb": 6,
      "pipeline_cache_slots": 1
    }
  },

  "ui": {
    "_comment": "UI defaults for every browser. prompt_font_px (11-22) is the prompt text size; moving the Generate tab's size slider keeps a size in that browser, and double-clicking it goes back to this.",
    "prompt_font_px": 14
  }
}
EOL

cat > dammit/config/models.json.template << 'EOL'
{
  "_comment": "Diffusion model registry for the Generate tab. Same entry shape as FUK's models.json (model_id, pipeline, components[{pattern}], tokenizer, pipeline_kwargs, enabled) plus DAMMIT fields: runner (which runner in dammit/core/engines drives it), modes, sample_rate, max_seconds, defaults. Weights load from defaults.json models_root, normally FUK's, so nothing is downloaded twice.",
  "ltx25_audio": {
    "label": "LTX-2.5 Audio",
    "description": "LTX-2.5 22B run audio-only: text to sound effects/ambience, retake regions of a sound, or make variations of one (e.g. a BOOM match).",
    "model_id": "Lightricks/LTX-2.5",
    "pipeline": "ltx2",
    "runner": "ltx2_audio",
    "modes": [
      "t2a",
      "retake",
      "variation"
    ],
    "sample_rate": 48000,
    "max_seconds": 20,
    "size_gb": 75,
    "_components_comment": "Audio-only needs no video VAE or upscaler, so they are left out: that saves 2.5 GB of RAM and the load time. The tokenizer and text_encoder_post_modules come from DiffSynth-Studio/LTX-2.5-Repackage (ModelScope only), the same files FUK uses.",
    "components": [
      {
        "pattern": "text_encoders/gemma4-12b-with-proj-ltx-2.5-bf16.safetensors"
      },
      {
        "model_id": "DiffSynth-Studio/LTX-2.5-Repackage",
        "pattern": "text_encoder_post_modules.safetensors"
      },
      {
        "pattern": "diffusion_models/ltx-2.5-22b-dev-transformer-bf16.safetensors"
      },
      {
        "pattern": "vae/ltx-2.5-audio-vae-bf16.safetensors"
      }
    ],
    "tokenizer": {
      "model_id": "DiffSynth-Studio/LTX-2.5-Repackage",
      "pattern": "tokenizer/"
    },
    "defaults": {
      "steps": 30,
      "cfg_scale": 3.0,
      "duration": 5.0,
      "strength": 0.6,
      "negative_prompt": "silent or muted audio, distorted audio, clipping, crackling artifacts, robotic, metallic artifacts, muffled, low quality, background music"
    },
    "enabled": true
  },
  "_ace_comment": "ACE-Step 1.5 (music). Download into models_root: ACE-Step/Ace-Step1.5 (acestep-v15-turbo/, Qwen3-Embedding-0.6B/, vae/, about 6 GB; the 1.7B 5Hz LM is not needed) and ACE-Step/acestep-v15-base (4.8 GB). Fits on a 24 GB card whole, so vram_preset 'none'.",
  "ace15_turbo": {
    "label": "ACE-Step 1.5 Turbo (music)",
    "description": "Text to music in seconds: 8 steps, about 1.3 s for 30 s of audio on a 4090. Captions plus optional lyrics ([Instrumental] for none), BPM and key.",
    "model_id": "ACE-Step/Ace-Step1.5",
    "pipeline": "ace_step",
    "runner": "ace_step",
    "sample_rate": 48000,
    "max_seconds": 240,
    "vram_preset": "none",
    "extra_configs": {
      "text_tokenizer_config": {
        "model_id": "ACE-Step/Ace-Step1.5",
        "pattern": "Qwen3-Embedding-0.6B/"
      },
      "silence_latent_config": {
        "model_id": "ACE-Step/Ace-Step1.5",
        "pattern": "acestep-v15-turbo/silence_latent.pt"
      }
    },
    "fields": [
      "lyrics",
      "bpm",
      "keyscale",
      "timesignature",
      "vocal_language"
    ],
    "modes": [
      "t2m"
    ],
    "size_gb": 6.3,
    "components": [
      {
        "pattern": "acestep-v15-turbo/model.safetensors"
      },
      {
        "pattern": "Qwen3-Embedding-0.6B/model.safetensors"
      },
      {
        "pattern": "vae/diffusion_pytorch_model.safetensors"
      }
    ],
    "defaults": {
      "steps": 8,
      "cfg_scale": 1.0,
      "shift": 3.0,
      "duration": 30,
      "lyrics": "[Instrumental]",
      "timesignature": "4",
      "vocal_language": "unknown"
    },
    "enabled": true
  },
  "ace15_base": {
    "label": "ACE-Step 1.5 Base (music, cover, repaint)",
    "description": "Undistilled ACE-Step: 50 steps with CFG. Text to music, cover (restyle an input while keeping its structure) and repaint (regenerate time ranges of a track).",
    "model_id": "ACE-Step/acestep-v15-base",
    "pipeline": "ace_step",
    "runner": "ace_step",
    "sample_rate": 48000,
    "max_seconds": 240,
    "vram_preset": "none",
    "extra_configs": {
      "text_tokenizer_config": {
        "model_id": "ACE-Step/Ace-Step1.5",
        "pattern": "Qwen3-Embedding-0.6B/"
      },
      "silence_latent_config": {
        "model_id": "ACE-Step/Ace-Step1.5",
        "pattern": "acestep-v15-turbo/silence_latent.pt"
      }
    },
    "fields": [
      "lyrics",
      "bpm",
      "keyscale",
      "timesignature",
      "vocal_language"
    ],
    "modes": [
      "t2m",
      "cover",
      "repaint"
    ],
    "size_gb": 6.3,
    "components": [
      {
        "pattern": "model.safetensors"
      },
      {
        "model_id": "ACE-Step/Ace-Step1.5",
        "pattern": "Qwen3-Embedding-0.6B/model.safetensors"
      },
      {
        "model_id": "ACE-Step/Ace-Step1.5",
        "pattern": "vae/diffusion_pytorch_model.safetensors"
      }
    ],
    "defaults": {
      "steps": 50,
      "cfg_scale": 4.0,
      "shift": 3.0,
      "duration": 30,
      "lyrics": "[Instrumental]",
      "timesignature": "4",
      "vocal_language": "unknown",
      "cover_strength": 0.5,
      "strength": 0.9
    },
    "enabled": true
  }
}
EOL

for cfg in defaults.json models.json; do
    if [ ! -f "dammit/config/$cfg" ]; then
        cp "dammit/config/$cfg.template" "dammit/config/$cfg"
        echo "  ✓ Created dammit/config/$cfg"
    else
        echo "  ✓ dammit/config/$cfg already exists (not overwriting)"
    fi
done

# ── Frontend ──────────────────────────────────────────────────────────────────
echo ""
echo "[5/5] Installing frontend dependencies..."
cd dammit/ui
if command -v bun &> /dev/null; then
    bun install
elif command -v npm &> /dev/null; then
    npm install
else
    echo "  ✗ Error: Neither bun nor npm found. Please install Node.js."
    exit 1
fi
cd "$SCRIPT_DIR"

echo ""
echo "============================================"
echo "✓ Installation Complete!"
echo "============================================"
echo ""
echo "Next steps:"
echo "  1. Edit dammit/config/defaults.json: set models_root (and optionally library_roots)."
echo "  2. ./start.sh  → UI at http://127.0.0.1:3001"
echo "  3. Library tab → add your BOOM root → Scan → Embed."
echo ""
echo "Live configs are never overwritten once they exist — after an update,"
echo "diff yours against the *.json.template to pick up new keys."
echo ""
