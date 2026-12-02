"""Download the models DAMMIT needs into <models_root>.

M1 needs only CLAP. Weights land at <models_root>/<org>/<name>, the same
layout DiffSynth and FUK use, so one models_root serves both projects.

    ./venv/bin/python -m dammit.utils.download_models            # CLAP from config
    ./venv/bin/python -m dammit.utils.download_models laion/clap-htsat-unfused
"""

from __future__ import annotations

import sys
from pathlib import Path

from dammit.core.config import load_defaults

# safetensors only: the CLAP repos also carry pytorch_model.bin duplicates.
ALLOW = ["*.json", "*.safetensors", "*.txt", "*.model"]


def model_dir(model_id: str, cfg: dict | None = None) -> Path | None:
    cfg = cfg or load_defaults()
    root = (cfg.get("models_root") or "").strip()
    return Path(root) / model_id if root else None


def ensure_model(model_id: str, cfg: dict | None = None, log=print) -> str:
    """Return a local path (or the hub id if no models_root is set), downloading if needed."""
    target = model_dir(model_id, cfg)
    if target is None:
        log(f"models_root is not set; {model_id} will use the Hugging Face cache")
        return model_id
    if (target / "config.json").exists() and any(target.glob("*.safetensors")):
        return str(target)
    from huggingface_hub import list_repo_files, snapshot_download

    log(f"Downloading {model_id} → {target}")
    target.mkdir(parents=True, exist_ok=True)
    files = list_repo_files(model_id)
    has_st = any(f.endswith(".safetensors") for f in files)
    allow = ALLOW if has_st else [*ALLOW, "pytorch_model.bin"]
    snapshot_download(repo_id=model_id, local_dir=str(target), allow_patterns=allow)
    if not has_st:
        _convert_bin_to_safetensors(target, log)
    return str(target)


def _convert_bin_to_safetensors(target: Path, log=print) -> None:
    """Some repos (laion/larger_clap_general) only publish pytorch_model.bin.
    Convert once so every later load is safetensors: no pickle, and mmap-able."""
    from transformers import AutoModel

    log(f"Converting {target.name} pytorch_model.bin → model.safetensors")
    model = AutoModel.from_pretrained(str(target))
    model.save_pretrained(str(target), safe_serialization=True)
    (target / "pytorch_model.bin").unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    cfg = load_defaults()
    ids = argv or [cfg["embed"]["model_id"]]
    for mid in ids:
        print(ensure_model(mid, cfg))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
