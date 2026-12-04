"""Stems → mix: per-stem gain and mute, dialogue ducking, loudness target, peak ceiling.

Order: stem gains → duck effects under dialogue → sum → loudness gain to the
target → true-peak limiter. The exported stems carry the same stem and
loudness gains, but not the limiter, so they sum back to the pre-limiter mix.
That's what a re-mix in a DAW wants.

Ducking. A sidechain on the dialogue's 50 ms RMS envelope: wherever dialogue
is above ``duck_threshold_db``, the effects drop by ``duck_db``, with a
120 ms attack and 450 ms release (a one-pole smoother on the gain, run
through lfilter). The point is to keep a swapped BOOM sound from walking over
a line.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from dammit.core.mix.loudness import SR, integrated_lufs, limit, sample_peak_db, true_peak_db

TARGETS = {"off": None, "streaming": -14.0, "web": -16.0, "ebu_r128": -23.0, "atsc_a85": -24.0}


@dataclass
class MixSettings:
    gains_db: dict[str, float] = field(default_factory=dict)      # per stem
    mutes: list[str] = field(default_factory=list)
    duck_db: float = 0.0                                          # 0 = off
    duck_threshold_db: float = -45.0
    target_lufs: float | None = None                              # None = no normalisation
    match_source: bool = False                                    # target = the source's loudness
    ceiling_dbtp: float = -1.0

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> MixSettings:
        keys = cls.__dataclass_fields__
        return cls(**{k: v for k, v in (d or {}).items() if k in keys})


def _envelope(x: np.ndarray, sr: int, win_s: float = 0.05) -> np.ndarray:
    mono = x.mean(axis=0) if x.ndim == 2 else x
    n = max(1, int(win_s * sr))
    cs = np.concatenate([[0.0], np.cumsum(mono.astype(np.float64) ** 2)])
    idx = np.arange(len(mono))
    lo = np.clip(idx - n // 2, 0, len(mono))
    hi = np.clip(idx + n // 2, 0, len(mono))
    ms = (cs[hi] - cs[lo]) / np.maximum(hi - lo, 1)
    return 10 * np.log10(ms + 1e-12)


def _smooth_gain(target: np.ndarray, sr: int, attack_s: float, release_s: float) -> np.ndarray:
    """One-pole smoothing with separate attack (gain falling) and release (rising) times.

    Decimated to 1 kHz so the recursive loop stays cheap even for minutes of audio.
    """
    step = max(1, sr // 1000)
    t = target[::step].astype(np.float64)
    a_att = math.exp(-1 / (attack_s * 1000))
    a_rel = math.exp(-1 / (release_s * 1000))
    out = np.empty_like(t)
    g = 1.0
    for i, v in enumerate(t):
        a = a_att if v < g else a_rel
        g = a * g + (1 - a) * v
        out[i] = g
    return np.interp(np.arange(len(target)), np.arange(len(out)) * step, out).astype(np.float32)


def duck_gain(dialogue: np.ndarray, sr: int, duck_db: float, threshold_db: float) -> np.ndarray:
    if duck_db <= 0:
        return np.ones(dialogue.shape[-1], np.float32)
    active = _envelope(dialogue, sr) > threshold_db
    target = np.where(active, 10 ** (-duck_db / 20), 1.0)
    return _smooth_gain(target, sr, attack_s=0.12, release_s=0.45)


def mix(stems: dict[str, np.ndarray], settings: MixSettings, sr: int = SR,
        source: np.ndarray | None = None) -> tuple[np.ndarray, dict[str, np.ndarray], dict[str, Any]]:
    """Returns (mix [2, T], post-fader stems, report)."""
    n = max(s.shape[1] for s in stems.values())
    post: dict[str, np.ndarray] = {}
    for name, s in stems.items():
        x = np.zeros((2, n), np.float32)
        y = s if s.shape[0] == 2 else np.repeat(s[:1], 2, axis=0)
        x[:, :y.shape[1]] = y[:2]
        g = 0.0 if name in settings.mutes else 10 ** (float(settings.gains_db.get(name, 0.0)) / 20)
        post[name] = x * g
    if settings.duck_db > 0 and "dialogue" in post and "effects" in post:
        post["effects"] = post["effects"] * duck_gain(post["dialogue"], sr, settings.duck_db,
                                                      settings.duck_threshold_db)[None, :]
    pre = sum(post.values())
    pre_lufs = integrated_lufs(pre, sr)

    target = settings.target_lufs
    source_lufs = integrated_lufs(source, sr) if source is not None else None
    if settings.match_source and source_lufs is not None and source_lufs > -70:
        target = source_lufs
    norm_db = 0.0
    if target is not None and pre_lufs > -70:
        # Never more than +24 dB: normalising near-silence shouldn't explode the floor.
        norm_db = float(np.clip(target - pre_lufs, -40.0, 24.0))
    out, gr = limit(pre * 10 ** (norm_db / 20), settings.ceiling_dbtp, sr)
    # Limiting a peaky mix lowers its loudness. On a FUK LTX clip, +19 dB of
    # normalisation met 5.5 dB of limiting and landed at -14.9 against a -14
    # target. So re-measure and top up the gain, up to three passes, until it
    # is within 0.2 LU. Each pass only adds gain the limiter then holds at
    # the ceiling.
    if target is not None and pre_lufs > -70:
        for _ in range(3):
            miss = target - integrated_lufs(out, sr)
            if abs(miss) <= 0.2 or norm_db + miss > 24.0:
                break
            norm_db += miss
            out, gr = limit(pre * 10 ** (norm_db / 20), settings.ceiling_dbtp, sr)
    g = 10 ** (norm_db / 20)
    post = {k: v * g for k, v in post.items()}
    report = {
        "settings": asdict(settings),
        "target_lufs": None if target is None else round(target, 2),
        "source_lufs": None if source_lufs is None else round(source_lufs, 2),
        "source_true_peak_db": None if source is None else round(true_peak_db(source, sr), 2),
        "pre_lufs": round(pre_lufs, 2),
        "normalise_db": round(norm_db, 2),
        "limiter_gr_db": gr,
        "lufs": round(integrated_lufs(out, sr), 2),
        "true_peak_db": round(true_peak_db(out, sr), 2),
        "sample_peak_db": round(sample_peak_db(out), 2),
        "duration": round(n / sr, 4),
    }
    return out, post, report
