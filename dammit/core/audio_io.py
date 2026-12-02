"""Audio decoding helpers built on libsndfile (soundfile).

Design constraint: library files can be 20-minute multichannel ambiences on
a network share. Nothing here decodes a whole file unless it is short:
embedding reads only the windows it needs (seeking), and peaks for long files
are sampled with strided reads.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Iterator
from pathlib import Path

import numpy as np

# Windows quieter than this (RMS, full scale = 1.0) are skipped when a file has
# others: trailing digital silence would otherwise match every quiet query.
SILENCE_RMS = 1e-4

# Files with more frames than this get strided (sampled) peaks instead of a
# full read. 48 kHz * 600 s = 10 minutes.
FULL_PEAKS_MAX_FRAMES = 48_000 * 600


def _sf():
    import soundfile as sf
    return sf


def window_starts(duration: float, window_s: float, hop_s: float, max_windows: int) -> list[float]:
    """Start times (s) for embedding windows.

    Short files get one window (CLAP repeat-pads it). Long files get a regular
    hop, plus a final window flush with the end so the tail is covered; past
    ``max_windows`` the windows are spread evenly over the whole file instead,
    so a long ambience is still sampled end to end.
    """
    if duration <= window_s:
        return [0.0]
    last = duration - window_s
    n = int(math.floor(last / hop_s)) + 1
    starts = [i * hop_s for i in range(n)]
    if last - starts[-1] > 1.0:
        starts.append(last)
    if len(starts) > max_windows:
        if max_windows <= 1:
            return [0.0]
        starts = [last * i / (max_windows - 1) for i in range(max_windows)]
    return starts


def _resample(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    if sr_in == sr_out:
        return x
    import torch
    import torchaudio.functional as AF

    t = torch.from_numpy(np.ascontiguousarray(x, dtype=np.float32))
    return AF.resample(t, sr_in, sr_out).numpy()


def load_windows(
    path: str | Path,
    target_sr: int,
    window_s: float,
    hop_s: float,
    max_windows: int,
) -> tuple[list[np.ndarray], list[float]]:
    """Decode embedding windows as mono float32 at ``target_sr``.

    Returns (windows, start_times). Silent windows are dropped unless every
    window is silent (then the first is kept, so the file still gets a vector).
    """
    sf = _sf()
    with sf.SoundFile(str(path)) as f:
        sr = f.samplerate
        frames = f.frames
        duration = frames / sr if sr else 0.0
        starts = window_starts(duration, window_s, hop_s, max_windows)
        win_frames = int(round(window_s * sr))
        raw: list[np.ndarray] = []
        for s in starts:
            if f.seekable():
                f.seek(int(round(s * sr)))
            data = f.read(min(win_frames, frames), dtype="float32", always_2d=True)
            raw.append(data.mean(axis=1) if data.shape[1] > 1 else data[:, 0])

    keep = [i for i, w in enumerate(raw) if w.size and float(np.sqrt(np.mean(w * w))) >= SILENCE_RMS]
    if not keep:
        keep = [0]
    windows = [_resample(raw[i], sr, target_sr) for i in keep]
    return windows, [starts[i] for i in keep]


def load_mono(path: str | Path, target_sr: int, max_seconds: float | None = None) -> np.ndarray:
    """Whole file (or its first max_seconds) as mono float32 at target_sr."""
    sf = _sf()
    with sf.SoundFile(str(path)) as f:
        n = f.frames if max_seconds is None else min(f.frames, int(max_seconds * f.samplerate))
        data = f.read(n, dtype="float32", always_2d=True)
        sr = f.samplerate
    mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
    return _resample(mono, sr, target_sr)


def compute_peaks(path: str | Path, buckets: int = 800) -> dict:
    """Min/max envelope for waveform display, across all channels.

    Returns {"peaks": [[min, max], ...], "duration": s, "sr": hz, "exact": bool}.
    """
    sf = _sf()
    with sf.SoundFile(str(path)) as f:
        frames, sr = f.frames, f.samplerate
        if frames <= 0:
            return {"peaks": [], "duration": 0.0, "sr": sr, "exact": True}
        buckets = max(1, min(buckets, frames))
        fpb = int(math.ceil(frames / buckets))
        mins = np.zeros(buckets, dtype=np.float32)
        maxs = np.zeros(buckets, dtype=np.float32)
        exact = frames <= FULL_PEAKS_MAX_FRAMES or not f.seekable()
        if exact:
            b = 0
            block = fpb * 256
            for data in f.blocks(blocksize=block, dtype="float32", always_2d=True):
                lo = data.min(axis=1)
                hi = data.max(axis=1)
                n_full = len(lo) // fpb
                rem = len(lo) - n_full * fpb
                if n_full:
                    k = min(n_full, buckets - b)
                    mins[b:b + k] = lo[:k * fpb].reshape(k, fpb).min(axis=1)
                    maxs[b:b + k] = hi[:k * fpb].reshape(k, fpb).max(axis=1)
                    b += k
                if rem and b < buckets:
                    mins[b] = lo[n_full * fpb:].min()
                    maxs[b] = hi[n_full * fpb:].max()
                    b += 1
                if b >= buckets:
                    break
        else:
            probe = min(fpb, 4096)
            for i in range(buckets):
                f.seek(i * fpb)
                data = f.read(probe, dtype="float32", always_2d=True)
                if data.size:
                    mins[i] = data.min()
                    maxs[i] = data.max()
    peaks = np.stack([mins, maxs], axis=1).round(4).tolist()
    return {"peaks": peaks, "duration": frames / sr, "sr": sr, "exact": exact}


def browser_playable(container: str | None, codec: str | None, channels: int | None) -> bool:
    """Whether a browser <audio> element can play the file as-is.

    Browsers don't play AIFF or RF64, and multichannel WAV support is patchy.
    """
    container = (container or "").lower()
    if (channels or 0) > 2:
        return False
    if container == "wav":
        return (codec or "") in ("pcm", "float")
    return container in ("flac", "mp3", "ogg")


def stream_wav16(path: str | Path, block_frames: int = 65536) -> Iterator[bytes]:
    """Transcode any libsndfile-readable file to a 16-bit PCM WAV byte stream.

    Used for audition of formats browsers can't play. More than two channels
    are reduced to the first two (L/R in film channel orders).
    """
    sf = _sf()
    with sf.SoundFile(str(path)) as f:
        ch_out = min(f.channels, 2)
        sr = f.samplerate
        data_bytes = f.frames * ch_out * 2
        if data_bytes > 0xFFFFFFFF - 36:
            # Too large for a RIFF header; trim (audition only).
            data_bytes = (0xFFFFFFFF - 36) // (ch_out * 2) * (ch_out * 2)
        yield _wav_header(sr, ch_out, data_bytes)
        sent = 0
        for block in f.blocks(blocksize=block_frames, dtype="int16", always_2d=True):
            if block.shape[1] > 2:
                block = block[:, :2]
            b = np.ascontiguousarray(block).tobytes()
            if sent + len(b) > data_bytes:
                b = b[: data_bytes - sent]
            sent += len(b)
            yield b
            if sent >= data_bytes:
                break


def _wav_header(sr: int, channels: int, data_bytes: int) -> bytes:
    byte_rate = sr * channels * 2
    return (
        b"RIFF" + struct.pack("<I", 36 + data_bytes) + b"WAVE"
        + b"fmt " + struct.pack("<IHHIIHH", 16, 1, channels, sr, byte_rate, channels * 2, 16)
        + b"data" + struct.pack("<I", data_bytes)
    )
