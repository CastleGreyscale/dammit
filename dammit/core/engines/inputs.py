"""Input audio for retake / variation: resolved server-side, never from a client path.

A source is one of:
    {"kind": "library", "id": <catalog file id>}
    {"kind": "generation", "id": <gen_id>}
    {"kind": "upload", "id": <upload token>}

plus an optional crop ``start`` / ``end`` in seconds. Uploads live in
``DATA_DIR/uploads`` under a content hash, so the same clip dropped twice is
stored once.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from dammit.paths import DATA_DIR

UPLOAD_RE = re.compile(r"^[0-9a-f]{16}\.[a-z0-9]{1,5}$")
UPLOAD_EXTS = {".wav", ".wave", ".bwf", ".aif", ".aiff", ".flac", ".mp3", ".ogg",
               # video: the Match tab extracts its audio track (PyAV)
               ".mp4", ".mov", ".mkv", ".webm", ".m4v"}


def uploads_dir() -> Path:
    return DATA_DIR / "uploads"


def save_upload(data: bytes, filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in UPLOAD_EXTS:
        raise ValueError(f"Unsupported audio type '{ext or '?'}'")
    token = hashlib.blake2b(data, digest_size=8).hexdigest() + ext
    d = uploads_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / token
    if not p.exists():
        p.write_bytes(data)
    return token


@dataclass
class InputAudio:
    samples: np.ndarray        # [channels, frames] float32
    sample_rate: int
    source: dict[str, Any]     # what was asked for, plus the label and crop actually used

    @property
    def duration(self) -> float:
        return self.samples.shape[1] / self.sample_rate


def resolve_path(source: dict[str, Any], catalog=None, generations=None) -> tuple[Path, str]:
    """(path, human label) for a source dict. Raises KeyError / ValueError."""
    kind = source.get("kind")
    sid = source.get("id")
    if kind == "library":
        if catalog is None:
            raise ValueError("library input needs the catalog")
        found = catalog.file_path(int(sid))
        if found is None:
            raise KeyError(f"library file {sid}")
        path, _ = found
        if not path.exists():
            raise KeyError(f"library file {sid} is offline ({path.parent})")
        return path, path.name
    if kind == "generation":
        if generations is None:
            raise ValueError("generation input needs the generation store")
        return generations.audio_path(str(sid)), f"generation {sid}"
    if kind == "upload":
        if not UPLOAD_RE.match(str(sid or "")):
            raise KeyError(f"upload {sid}")
        p = uploads_dir() / str(sid)
        if not p.exists():
            raise KeyError(f"upload {sid}")
        return p, str(source.get("name") or sid)
    raise ValueError(f"Unknown input kind '{kind}'")


def load_input(source: dict[str, Any], max_seconds: float, catalog=None,
               generations=None) -> InputAudio:
    """Read the source, crop to [start, end], and cap the length at max_seconds."""
    import soundfile as sf

    path, label = resolve_path(source, catalog, generations)
    with sf.SoundFile(str(path)) as f:
        sr = f.samplerate
        total = f.frames / sr
        start = max(0.0, float(source.get("start") or 0.0))
        end = source.get("end")
        end = total if end in (None, "") else min(float(end), total)
        if end - start > max_seconds:
            end = start + max_seconds
        if end <= start:
            raise ValueError(f"Empty input range {start:.2f}–{end:.2f}s (file is {total:.2f}s)")
        f.seek(int(round(start * sr)))
        data = f.read(int(round((end - start) * sr)), dtype="float32", always_2d=True)
    return InputAudio(
        samples=np.ascontiguousarray(data.T),
        sample_rate=sr,
        source={**source, "label": label, "start": round(start, 4), "end": round(end, 4),
                "file_duration": round(total, 4)},
    )
