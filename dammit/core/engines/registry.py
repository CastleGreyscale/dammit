"""The diffusion model registry: ``models.json``.

Same shape as FUK's models.json (model_id, pipeline, components[{pattern}],
tokenizer/processor, pipeline_kwargs, enabled), plus the fields the Generate
tab needs: ``runner`` (which DAMMIT runner drives it), ``modes``,
``sample_rate`` and ``max_seconds``.

Reading the registry never imports DiffSynth, so the UI can list models
without the server paying for a multi-second import.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dammit.paths import CONFIG_DIR

MODELS_FILE = "models.json"


def load_models(config_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Registry entries keyed by model key, with ``_comment`` keys dropped."""
    path = Path(config_dir or CONFIG_DIR) / MODELS_FILE
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith("_") and isinstance(v, dict)}


def public_models(models: dict[str, dict[str, Any]], models_root: str | None) -> list[dict[str, Any]]:
    """What the UI needs per model: label, modes, limits and whether its weights are on disk."""
    out = []
    for key, e in models.items():
        missing = missing_components(e, models_root)
        out.append({
            "key": key,
            "label": e.get("label", key),
            "description": e.get("description", ""),
            "runner": e.get("runner"),
            "modes": e.get("modes", []),
            "sample_rate": e.get("sample_rate"),
            "max_seconds": e.get("max_seconds"),
            "defaults": e.get("defaults", {}),
            "fields": e.get("fields", []),
            "size_gb": e.get("size_gb"),
            "enabled": e.get("enabled", True),
            "installed": not missing,
            "missing": missing,
        })
    return out


def missing_components(entry: dict[str, Any], models_root: str | None) -> list[str]:
    """Component files not found under models_root (DiffSynth's <root>/<model_id>/<pattern>).

    Patterns with glob characters are checked with Path.glob. An empty
    models_root can't be checked, so nothing is reported missing.
    """
    if not models_root:
        return []
    root = Path(models_root)
    primary = entry.get("model_id", "")
    missing = []
    parts = list(entry.get("components", []))
    for key in ("tokenizer", "processor"):
        if entry.get(key):
            parts.append(entry[key])
    parts.extend(entry.get("extra_configs", {}).values())
    for comp in parts:
        base = root / comp.get("model_id", primary)
        pattern = comp["pattern"]
        if any(ch in pattern for ch in "*?["):
            found = any(base.glob(pattern))
        else:
            found = (base / pattern).exists()
        if not found:
            missing.append(f"{comp.get('model_id', primary)}/{pattern}")
    return missing
