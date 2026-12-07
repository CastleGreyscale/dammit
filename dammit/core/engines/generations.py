"""Generated audio on disk: one directory per generation.

    <outputs_dir>/<gen_id>/audio.wav      float32, the model's own rate and channels
    <outputs_dir>/<gen_id>/metadata.json  model, mode, every resolved parameter, input ref

``gen_id`` is ``YYYYMMDD-HHMMSS-xxxxxx``. It sorts by time, and it is the only
handle the API accepts: ids are matched against GEN_ID_RE before any path is
built, so a client can't walk out of outputs_dir.

The WAV keeps samples above 1.0 rather than clipping them, for the same reason
FUK's audio sidecar does: it shows what the model actually produced, and the
mixer decides on gain later.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

import numpy as np

from dammit.paths import DATA_DIR

GEN_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
AUDIO_NAME = "audio.wav"
META_NAME = "metadata.json"


def resolve_outputs_dir(cfg: dict[str, Any]) -> Path:
    d = cfg.get("generate", {}).get("outputs_dir") or ""
    return Path(d).expanduser() if d else DATA_DIR / "generations"


class GenerationStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def new_id(self) -> str:
        return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)

    def dir_of(self, gen_id: str) -> Path:
        if not GEN_ID_RE.match(gen_id or ""):
            raise KeyError(gen_id)
        return self.root / gen_id

    def audio_path(self, gen_id: str) -> Path:
        p = self.dir_of(gen_id) / AUDIO_NAME
        if not p.exists():
            raise KeyError(gen_id)
        return p

    def save(self, gen_id: str, audio: np.ndarray, sample_rate: int,
             meta: dict[str, Any]) -> dict[str, Any]:
        """audio: [channels, samples] float. Returns the metadata as written."""
        import soundfile as sf

        d = self.dir_of(gen_id)
        d.mkdir(parents=True, exist_ok=True)
        data = np.ascontiguousarray(np.asarray(audio, dtype=np.float32).T)   # -> [samples, ch]
        sf.write(str(d / AUDIO_NAME), data, int(sample_rate), subtype="FLOAT")
        peak = float(np.abs(data).max()) if data.size else 0.0
        meta = {
            **meta,
            "id": gen_id,
            "created_at": meta.get("created_at", time.time()),
            "sample_rate": int(sample_rate),
            "channels": int(data.shape[1]) if data.ndim == 2 else 1,
            "duration": round(data.shape[0] / sample_rate, 4),
            "peak": round(peak, 4),
        }
        tmp = d / (META_NAME + ".tmp")
        tmp.write_text(json.dumps(meta, indent=2, default=str))
        tmp.replace(d / META_NAME)
        return meta

    def get(self, gen_id: str) -> dict[str, Any]:
        p = self.dir_of(gen_id) / META_NAME
        if not p.exists():
            raise KeyError(gen_id)
        return json.loads(p.read_text(encoding="utf-8"))

    def list(self, limit: int = 200) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        out = []
        for d in sorted(self.root.iterdir(), reverse=True):
            if not GEN_ID_RE.match(d.name) or not (d / META_NAME).exists():
                continue
            try:
                out.append(json.loads((d / META_NAME).read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
            if len(out) >= limit:
                break
        return out

    def delete(self, gen_id: str) -> bool:
        d = self.dir_of(gen_id)
        if not d.exists():
            return False
        shutil.rmtree(d)
        return True
