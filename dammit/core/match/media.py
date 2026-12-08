"""Load audio from audio or video files, and find AV generations to match.

Video goes through PyAV (already a dependency for DiffSynth's LTX-2 module),
so an mp4 straight out of FUK, or anywhere else, works without ffmpeg on PATH.
Everything is returned as float32 [channels, samples] at ``SR``.

Sources. ``match.source_roots`` lists folders to offer as AV generations. Left
empty it is FUK's cache (found through cuss.toml, wherever FUK is installed:
``dammit.paths.fuk_cache_dir``), where every LTX-2.5 / MiniMax-H3 run leaves a
``generated.wav`` sidecar: the model's float32 audio before the lossy mp4 mux.
A sidecar is preferred over its mp4. Sources are referenced by a hash of their
path, never by the path itself.

Silent videos (Wan, SeedVR upscales) are offered too, flagged ``silent``.
There are no events to match in them, but the bed can still be spotted from
the picture (``describe.py``) and swapped in. ``load_media(allow_silent=True)``
returns silence for the picture's length so the session timeline, renders and
the Mix tab all line up with the video.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import numpy as np

SR = 48000
AUDIO_EXTS = {".wav", ".wave", ".bwf", ".aif", ".aiff", ".flac", ".mp3", ".ogg"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


def default_source_roots() -> list[str]:
    """Where FUK's renders are, wherever this machine's FUK keeps them: its
    project-less cache plus the render folders of recently opened projects
    (both published by FUK in cuss.toml)."""
    from dammit.paths import fuk_cache_dir, fuk_project_cache_dirs

    return [str(fuk_cache_dir())] + [str(d) for d in fuk_project_cache_dirs()]


def source_id(path: Path | str) -> str:
    return hashlib.blake2b(str(path).encode(), digest_size=8).hexdigest()


def load_media(path: Path | str, sr: int = SR, max_seconds: float | None = None,
               allow_silent: bool = False) -> np.ndarray:
    """float32 [channels, samples] at ``sr`` from any audio or video file.

    A video with no audio track raises, unless ``allow_silent``: then it's
    stereo silence as long as the picture (capped at ``max_seconds``).
    """
    import torch
    import torchaudio

    path = Path(path)
    if path.suffix.lower() in VIDEO_EXTS:
        if allow_silent and not has_audio(path):
            from dammit.core.mix.mux import video_duration

            dur = video_duration(path)
            if dur is None:
                raise ValueError(f"{path.name} has no audio track and no readable picture length")
            if max_seconds is not None:
                dur = min(dur, max_seconds)
            return np.zeros((2, int(round(dur * sr))), np.float32)
        data, in_sr = _decode_av(path, max_seconds)
    else:
        import soundfile as sf
        with sf.SoundFile(str(path)) as f:
            in_sr = f.samplerate
            n = f.frames if max_seconds is None else min(f.frames, int(max_seconds * in_sr))
            data = f.read(n, dtype="float32", always_2d=True).T
    x = torch.from_numpy(np.ascontiguousarray(data, dtype=np.float32))
    if in_sr != sr:
        x = torchaudio.functional.resample(x, in_sr, sr)
    return x.numpy()


def _decode_av(path: Path, max_seconds: float | None) -> tuple[np.ndarray, int]:
    import av

    with av.open(str(path)) as c:
        if not c.streams.audio:
            raise ValueError(f"{path.name} has no audio track")
        stream = c.streams.audio[0]
        in_sr = stream.rate
        chunks = []
        total = 0
        limit = None if max_seconds is None else int(max_seconds * in_sr)
        for frame in c.decode(stream):
            a = frame.to_ndarray()
            if a.dtype.kind == "i":
                a = a.astype(np.float32) / float(np.iinfo(a.dtype).max)
            a = a.astype(np.float32)
            if frame.format.is_planar:
                arr = a                                # [channels, n]
            else:
                arr = a.reshape(-1, len(frame.layout.channels)).T
            chunks.append(arr)
            total += arr.shape[1]
            if limit is not None and total >= limit:
                break
    data = np.concatenate(chunks, axis=1) if chunks else np.zeros((1, 0), np.float32)
    if limit is not None:
        data = data[:, :limit]
    return data, in_sr


def list_sources(roots: list[str], limit: int = 300) -> list[dict[str, Any]]:
    """AV generations under ``roots``, newest first.

    In each folder a ``generated.wav`` sidecar wins over the video beside it.
    Videos without an audio track come back as kind ``silent``.
    Bounded: at most ``limit`` results and 20k directory entries per root, so a
    huge cache can't stall the request.
    """
    found: list[tuple[float, Path, str]] = []
    for root in roots:
        r = Path(root).expanduser()
        if not r.is_dir():
            continue
        seen = 0
        for dirpath, dirnames, filenames in os.walk(r):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            seen += len(filenames)
            if seen > 20000:
                break
            names = set(filenames)
            if "generated.wav" in names:
                p = Path(dirpath) / "generated.wav"
                found.append((p.stat().st_mtime, p, "sidecar"))
                continue
            for n in filenames:
                if Path(n).suffix.lower() in VIDEO_EXTS and not n.startswith("."):
                    p = Path(dirpath) / n
                    found.append((p.stat().st_mtime, p, "video" if has_audio(p) else "silent"))
    found.sort(key=lambda t: t[0], reverse=True)
    out = []
    for mtime, p, kind in found[:limit]:
        out.append({
            "id": source_id(p), "kind": kind, "silent": kind == "silent",
            "name": f"{p.parent.parent.name}/{p.parent.name}/{p.name}",
            "mtime": mtime, "path": str(p), "prompt": read_prompt(p),
        })
    return out


def has_audio(path: Path) -> bool:
    """Whether a video has an audio stream (container header only, milliseconds).

    FUK writes silent mp4s too (Wan, SeedVR upscales).
    """
    try:
        import av

        with av.open(str(path)) as c:
            return bool(c.streams.audio)
    except Exception:  # noqa: BLE001 - unreadable media is simply not offered
        return False


def read_prompt(media: Path) -> str | None:
    """The generation prompt from a FUK metadata.json beside the media, if any.

    FUK writes the full request there. The prompt names what the scene should
    sound like ("a rain-soaked city street at night"), which is the best text
    query there is for the bed.
    """
    import json

    meta = media.parent / "metadata.json"
    if not meta.exists():
        return None
    try:
        m = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    p = m.get("prompt") or (m.get("params") or {}).get("prompt")
    return p.strip() if isinstance(p, str) and p.strip() else None
