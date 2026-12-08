"""Config loading.

``defaults.json`` is the only live config for M0/M1. Keys starting with ``_``
are comments (the FUK convention) and are stripped on load. Missing keys fall
back to ``BUILTIN_DEFAULTS`` so an old live config keeps working after an
update adds keys to the template.

The Library tab edits ``library_roots`` in place; ``save_library_roots``
rewrites only that key and leaves every other key (and its comments) alone.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from dammit.paths import CONFIG_DIR, DATA_DIR

DEFAULTS_FILE = "defaults.json"

BUILTIN_DEFAULTS: dict[str, Any] = {
    "models_root": "",
    "library_roots": [],
    "index_dir": "",
    "index": {
        "extensions": [".wav", ".wave", ".bwf", ".aif", ".aiff", ".aifc", ".flac", ".mp3", ".ogg"],
        "skip_hidden": True,
        "scan_workers": 8,
        "quick_hash_bytes": 65536,
    },
    "embed": {
        "model_id": "laion/larger_clap_general",
        "window_s": 10.0,
        "hop_s": 5.0,
        "max_windows": 12,
        "batch_windows": 64,
        "decode_workers": 6,
        "shard_files": 500,
        "device": "auto",
        "dtype": "fp16",
    },
    "search": {
        "default_limit": 200,
        "rrf_k": 60,
        "text_template": "This is a sound of {}",
        "text_length_penalty": 0.03,
    },
    "match": {
        "source_roots": [],   # extra folders; FUK's render folders are always included (cuss.toml)
        "sessions_dir": "",
        "max_seconds": 300,
        "candidates": 8,
        "tail_s": 1.5,
        "generate_model": "ltx25_audio",
        "generate_strength": 0.45,
        "silent_bed_lufs": -30.0,
    },
    "describe": {
        "enabled": True,
        "auto": True,
        "ollama_host": "http://localhost:11434",
        "model": "qwen3-vl:8b",
        "frames": 6,
        "max_size": 512,
        "timeout_s": 120,
        "max_tokens": 4096,
    },
    "generate": {
        "outputs_dir": "",
        "vram": {
            "preset": "low",
            "buffer_gb": 6,
            "pipeline_cache_slots": 1,
        },
    },
    "ui": {
        "prompt_font_px": 14,
    },
}

_write_lock = threading.Lock()


def _strip_comments(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_comments(v) for k, v in obj.items() if not k.startswith("_")}
    if isinstance(obj, list):
        return [_strip_comments(v) for v in obj]
    return obj


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_defaults(config_dir: Path | None = None) -> dict[str, Any]:
    config_dir = Path(config_dir or CONFIG_DIR)
    path = config_dir / DEFAULTS_FILE
    live: dict[str, Any] = {}
    if path.exists():
        with open(path, encoding="utf-8") as f:
            live = _strip_comments(json.load(f))
    cfg = _deep_merge(BUILTIN_DEFAULTS, live)
    cfg["library_roots"] = normalize_roots(cfg.get("library_roots") or [])
    return cfg


def normalize_roots(roots: list[Any]) -> list[dict[str, str]]:
    """Accept bare strings or {path, label} dicts; return dicts with absolute paths."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for r in roots:
        if isinstance(r, str):
            r = {"path": r}
        path = str(r.get("path") or "").strip()
        if not path:
            continue
        path = os.path.abspath(os.path.expanduser(path))
        if path in seen:
            continue
        seen.add(path)
        out.append({"path": path, "label": str(r.get("label") or Path(path).name)})
    return out


def resolve_index_dir(cfg: dict[str, Any]) -> Path:
    raw = (cfg.get("index_dir") or "").strip()
    p = Path(os.path.expanduser(raw)) if raw else DATA_DIR / "index"
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_library_roots(roots: list[dict[str, str]], config_dir: Path | None = None) -> None:
    """Rewrite library_roots in the live defaults.json, preserving everything else."""
    config_dir = Path(config_dir or CONFIG_DIR)
    path = config_dir / DEFAULTS_FILE
    with _write_lock:
        raw: dict[str, Any] = {}
        if path.exists():
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
        raw["library_roots"] = normalize_roots(roots)
        config_dir.mkdir(parents=True, exist_ok=True)
        # Atomic replace: a crash mid-write must not leave a truncated config.
        fd, tmp = tempfile.mkstemp(dir=config_dir, prefix=".defaults.", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(raw, f, indent=2)
                f.write("\n")
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
