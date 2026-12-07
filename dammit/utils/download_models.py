"""Download the models DAMMIT needs into <models_root>.

Weights land at <models_root>/<org>/<name>, the same layout DiffSynth and FUK
use, so one models_root serves both projects. `dammit models get` is the
front end; this module is the plumbing.

    ensure_model         CLAP (a transformers model, from Hugging Face)
    download_component   one DiffSynth component: <model_id>/<pattern>, trying
                         Hugging Face then ModelScope (or the reverse)
    entry_targets        every component a models.json entry needs

    python -m dammit.utils.download_models            # CLAP from config
    python -m dammit.utils.download_models laion/clap-htsat-unfused
"""

from __future__ import annotations

import os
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


# Neither hub carries everything: DiffSynth-Studio's repackages (Demucs,
# LTX-2.5's post modules) are ModelScope-first, while Hugging Face is usually
# far faster for what exists on both. So each component tries the preferred
# hub and falls back to the other, as FUK's downloader does.
SOURCES = ("huggingface", "modelscope")


def entry_targets(entry: dict) -> list[tuple[str, str]]:
    """(model_id, pattern) for every file a models.json entry loads — the same
    parts registry.missing_components checks."""
    primary = entry.get("model_id", "")
    parts = list(entry.get("components", []))
    for key in ("tokenizer", "processor"):
        if entry.get(key):
            parts.append(entry[key])
    parts.extend(entry.get("extra_configs", {}).values())
    return [(c.get("model_id", primary), c["pattern"]) for c in parts]


def _remove_truncated(models_root: Path, model_id: str, pattern: str, log=print) -> None:
    """The hub downloaders skip a file that already exists by name, so a shard
    cut short by a full disk or a dropped connection was never replaced and
    the model failed to load. Delete those so they download again."""
    import glob

    from cuss.weights import safetensors_problem

    root = models_root / model_id
    if not root.is_dir():
        return
    expanded = "*" if pattern in ("", "./") else (pattern + "*" if pattern.endswith("/") else pattern)
    for rel in glob.glob(expanded, root_dir=str(root), recursive=True):
        f = root / rel
        if f.is_file() and f.suffix == ".safetensors" and (why := safetensors_problem(f)):
            log(f"  ! {f.name} is {why}; deleting so it downloads again")
            f.unlink()


def download_component(model_id: str, pattern: str, *, models_root: Path,
                       prefer: str = "huggingface", log=print) -> str | None:
    """Fetch <models_root>/<model_id>/<pattern>. Returns the local path, or
    None if every hub failed (reported, not raised: one unreachable file
    shouldn't abandon a 40 GB download)."""
    # DiffSynth reads the base path when a ModelConfig is built.
    os.environ["DIFFSYNTH_MODEL_BASE_PATH"] = str(models_root)
    from diffsynth.core import ModelConfig

    _remove_truncated(models_root, model_id, pattern, log)
    order = [prefer] + [s for s in SOURCES if s != prefer]
    errors = {}
    for source in order:
        try:
            config = ModelConfig(model_id=model_id, origin_file_pattern=pattern,
                                 download_source=source, skip_download=False)
            config.download_if_necessary()
            if not config.path:   # the hub resolved but matched no files
                raise FileNotFoundError(f"{source} matched no files for {pattern!r}")
            return config.path
        except KeyboardInterrupt:
            raise
        except Exception as e:  # noqa: BLE001 — try the other hub, then report
            errors[source] = f"{type(e).__name__}: {e}"
            if len(errors) < len(order):
                log(f"  ! {source} failed ({type(e).__name__}); trying the other hub")
    for source, err in errors.items():
        log(f"  ✗ {model_id}/{pattern} — {source}: {err[:160]}")
    return None


def main(argv: list[str]) -> int:
    cfg = load_defaults()
    ids = argv or [cfg["embed"]["model_id"]]
    for mid in ids:
        print(ensure_model(mid, cfg))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
