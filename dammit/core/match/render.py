"""Render a match session: swap library sounds into the effects stem.

For each event marked ``swap`` (or ``generate``, which starts from a swap):

1. Read the candidate around its matched window, and find its attack: the
   first frame within ``ATTACK_DB`` of the segment's peak, pulled back to where
   it leaves the floor. That's the same onset rule the detector uses.
2. Place the candidate so its attack lands on the event's onset. Then refine
   by cross-correlating the two envelopes within ±``ALIGN_S``, because a
   threshold onset is only good to about a frame.
3. Length: the event's duration plus a natural tail (``tail_s``, cut short at
   the next event), with a fade-out.
4. Level: match RMS over the event span (in dB, clamped to ±24 dB), plus the
   decision's own ``gain_db``.
5. ``replace`` (default) ducks the original effects to silence under the new
   sound, with short fades. ``layer`` mixes both.

The mix is dialogue + the new effects. Everything stays on the source
timeline, sample-for-sample, so M4 can mux it straight back onto the video.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from dammit.core.match.events import HOP_S, envelope_db

ATTACK_DB = 18.0
ALIGN_S = 0.06
FADE_IN_S = 0.004
FADE_OUT_S = 0.12
DUCK_FADE_S = 0.015


@dataclass
class Placement:
    event: int
    file_id: int
    offset: float          # source time where the candidate's sample 0 lands
    cand_start: float      # candidate time read from
    length: float
    gain_db: float
    align_ms: float
    # How the candidate was read, so the AAF export rebuilds the placed audio
    # sample for sample (the same read gives the same resampled samples).
    read_start: float = 0.0    # load_candidate start
    read_dur: float = 0.0      # load_candidate duration
    read_offset: int = 0       # first placed sample within that read


def attack_time(x: np.ndarray, sr: int) -> float:
    """Seconds into ``x`` where the main attack starts."""
    env = envelope_db(x, sr)
    if env.size == 0:
        return 0.0
    peak = float(env.max())
    floor = float(np.percentile(env, 10))
    hit = int(np.argmax(env >= peak - ATTACK_DB))
    k = hit
    while k > 0 and env[k - 1] > floor + 3 and env[k - 1] < env[k]:
        k -= 1
    return k * HOP_S


def _env_lin(x: np.ndarray, sr: int) -> np.ndarray:
    return 10 ** (envelope_db(x, sr) / 20)


def refine_offset(target: np.ndarray, cand: np.ndarray, sr: int, max_s: float = ALIGN_S) -> float:
    """Shift (s) to add to the candidate so its envelope best matches the target's."""
    a, b = _env_lin(target, sr), _env_lin(cand, sr)
    n = min(len(a), len(b))
    if n < 4:
        return 0.0
    a = (a[:n] - a[:n].mean()) / (a[:n].std() + 1e-9)
    b = (b[:n] - b[:n].mean()) / (b[:n].std() + 1e-9)
    lags = range(-int(max_s / HOP_S), int(max_s / HOP_S) + 1)

    def score(lag: int) -> float:
        if lag >= 0:
            return float(np.dot(a[lag:], b[:n - lag])) / max(1, n - lag)
        return float(np.dot(a[:n + lag], b[-lag:])) / max(1, n + lag)

    return max(lags, key=score) * HOP_S


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt((x ** 2).mean() + 1e-12))


def _fade(n: int, fin: int, fout: int) -> np.ndarray:
    g = np.ones(n, np.float32)
    if fin > 0:
        g[:min(fin, n)] = np.linspace(0, 1, min(fin, n), dtype=np.float32)
    if fout > 0:
        k = min(fout, n)
        g[n - k:] *= np.linspace(1, 0, k, dtype=np.float32)
    return g


def loop_to(x: np.ndarray, n: int, sr: int, xfade_s: float = 1.0) -> np.ndarray:
    """Repeat ``x`` to ``n`` samples with equal-power crossfades at each seam."""
    if x.shape[1] >= n:
        return x[:, :n]
    xf = min(int(xfade_s * sr), x.shape[1] // 3)
    if xf < 16:
        reps = int(np.ceil(n / max(1, x.shape[1])))
        return np.tile(x, (1, reps))[:, :n]
    t = np.linspace(0, np.pi / 2, xf, dtype=np.float32)
    fin, fout = np.sin(t)[None, :], np.cos(t)[None, :]
    out = x.copy()
    while out.shape[1] < n:
        tail = out[:, -xf:] * fout + x[:, :xf] * fin
        out = np.concatenate([out[:, :-xf], tail, x[:, xf:]], axis=1)
    return out[:, :n]


SILENT_RMS = 1e-5            # −100 dBFS: below this the original has no floor to match


def render_bed(effects: np.ndarray, sr: int, bed: dict[str, Any], events: list[dict[str, Any]],
               load_candidate: Callable[[int, float, float], np.ndarray],
               silent_lufs: float = -30.0) -> tuple[np.ndarray, np.ndarray, dict]:
    """(bed layer, mask for the original effects, info) for a swapped bed.

    The library ambience starts at its matched window and is crossfade-looped
    to the clip length. Its level matches the original's floor: the RMS of the
    effects outside every event span. ``replace`` (the default) silences the
    original outside event spans, so the events, kept or swapped, still sit on
    top. ``layer`` keeps the original and adds the bed under it.

    A silent source (a picture with no audio) has no floor to match: the ratio
    would hit the −36 dB clamp. So the bed is levelled to ``silent_lufs``
    instead (``match.silent_bed_lufs``). −30 LUFS sits an ambience well under
    dialogue mixed near −24, and the gain slider trims from there.
    """
    ch, total = effects.shape
    d = bed.get("decision") or {}
    seg = load_candidate(int(d["file_id"]), float(d.get("match_t", 0.0)), total / sr + 2.0)
    if seg.shape[1] == 0:
        return np.zeros_like(effects), np.ones(total, np.float32), {}
    if seg.shape[0] != ch:
        seg = np.repeat(seg.mean(axis=0, keepdims=True), ch, axis=0)
    if seg.shape[1] < total:
        whole = load_candidate(int(d["file_id"]), 0.0, 600.0)
        if whole.shape[0] != ch:
            whole = np.repeat(whole.mean(axis=0, keepdims=True), ch, axis=0)
        seg = loop_to(np.concatenate([seg, whole], axis=1) if whole.shape[1] else seg, total, sr)
    layer = seg[:, :total].copy()
    inside = np.zeros(total, bool)
    for ev in events:
        inside[int(ev["start"] * sr):int(ev["end"] * sr)] = True
    ref = _rms(effects[:, ~inside]) if (~inside).sum() > sr * 0.2 else _rms(effects)
    got = _rms(layer)
    level = "floor"
    if ref < SILENT_RMS:
        from dammit.core.mix.loudness import SILENCE, integrated_lufs

        lu = integrated_lufs(layer, sr)
        auto_db = float(np.clip(silent_lufs - lu, -36, 24)) if lu > SILENCE else 0.0
        level = f"{silent_lufs:g} LUFS"
    else:
        auto_db = float(np.clip(20 * np.log10(ref / got), -36, 24)) if got > 1e-7 else 0.0
    gain_db = auto_db + float(d.get("gain_db", 0.0))
    fade = int(0.05 * sr)
    layer *= (10 ** (gain_db / 20)) * _fade(total, fade, fade)[None, :]
    mask = np.ones(total, np.float32)
    if d.get("blend", "replace") == "replace":
        mask = inside.astype(np.float32)
        k = np.ones(int(0.03 * sr), np.float32) / int(0.03 * sr)       # soften the edges
        # float32 sums can land a hair over 1 (CPU-dependent order): it's a gain, so clip.
        mask = np.clip(np.convolve(mask, k, mode="same"), 0.0, 1.0).astype(np.float32)
    return layer, mask, {"file_id": int(d["file_id"]), "gain_db": round(gain_db, 2),
                         "blend": d.get("blend", "replace"), "level": level}


def render_swaps(effects: np.ndarray, sr: int, events: list[dict[str, Any]],
                 load_candidate: Callable[[int, float, float], np.ndarray],
                 tail_s: float = 1.5, level_ref: np.ndarray | None = None,
                 parts: dict[str, np.ndarray] | None = None) -> tuple[np.ndarray, list[Placement]]:
    """New effects stem with swapped events. ``load_candidate(file_id, start_s, dur_s)``
    returns [channels, samples] at ``sr``. ``parts``, when given, receives the
    two layers the stem is made of: ``ducked`` (the original effects, ducked
    under each replace) and ``layers`` (the placed library sounds), which the
    AAF export keeps apart."""
    out = effects.copy()
    ref_fx = effects if level_ref is None else level_ref
    ch, total = out.shape
    duck = np.ones(total, np.float32)
    layers = np.zeros_like(out)
    placements: list[Placement] = []
    starts = [ev["start"] for ev in events]

    for i, ev in enumerate(events):
        d = ev.get("decision") or {}
        if d.get("mode") not in ("swap", "generate") or d.get("file_id") is None:
            continue
        cand = next((c for c in ev.get("candidates", []) if c["file_id"] == d["file_id"]), None)
        match_t = float(d.get("match_t", cand["match_t"] if cand else 0.0))
        # read a little before the matched window so its attack can't be cut off
        pre = min(match_t, 0.5)
        later = [s for s in starts if s > ev["start"] + 1e-3]
        next_on = later[0] if later else total / sr
        length = (ev["end"] - ev["start"]) + max(0.0, min(tail_s, next_on - ev["end"] + tail_s * 0.5))
        seg = load_candidate(int(d["file_id"]), match_t - pre, pre + 10.0)
        if seg.shape[1] == 0:
            continue
        if seg.shape[0] != ch:
            seg = np.repeat(seg.mean(axis=0, keepdims=True), ch, axis=0)
        att = attack_time(seg[:, :int((pre + 10.0) * sr)], sr)
        cand_start = att                                      # in seg time
        a0 = int(round(ev["start"] * sr))
        n = int(round(length * sr))
        n = min(n, total - a0, seg.shape[1] - int(cand_start * sr))
        if n <= 0:
            continue
        piece = seg[:, int(cand_start * sr):int(cand_start * sr) + n]
        # fine alignment against the original event
        target = ref_fx[:, a0:a0 + n]
        shift = refine_offset(target, piece, sr) if d.get("align", True) else 0.0
        a0 = max(0, a0 + int(round(shift * sr)))
        n = min(n, total - a0)
        piece = piece[:, :n]
        span = int(round((ev["end"] - ev["start"]) * sr))
        ref = _rms(ref_fx[:, a0:a0 + max(span, 1)])
        got = _rms(piece[:, :max(span, 1)])
        auto_db = float(np.clip(20 * np.log10(ref / got), -24, 24)) if got > 1e-7 else 0.0
        gain_db = auto_db + float(d.get("gain_db", 0.0))
        piece = piece * (10 ** (gain_db / 20)) * _fade(n, int(FADE_IN_S * sr), int(FADE_OUT_S * sr))[None, :]
        layers[:, a0:a0 + n] += piece
        if d.get("blend", "replace") == "replace":
            dz = _fade(n, int(DUCK_FADE_S * sr), int(FADE_OUT_S * sr))
            duck[a0:a0 + n] = np.minimum(duck[a0:a0 + n], 1 - dz)
        placements.append(Placement(event=i, file_id=int(d["file_id"]), offset=a0 / sr,
                                    cand_start=match_t - pre + cand_start, length=n / sr,
                                    gain_db=round(gain_db, 2), align_ms=round(shift * 1000, 1),
                                    read_start=match_t - pre, read_dur=pre + 10.0,
                                    read_offset=int(cand_start * sr)))
    ducked = out * duck[None, :]
    if parts is not None:
        parts["ducked"], parts["layers"] = ducked, layers
    return ducked + layers, placements


def mute_curve(n: int, sr: int) -> np.ndarray:
    """Gain over a muted event's span: a 10 ms fade down, a 50 ms fade up."""
    return 1 - _fade(n, int(0.01 * sr), int(0.05 * sr))


def placement_audio(p: dict[str, Any], load_candidate: Callable[[int, float, float], np.ndarray],
                    channels: int, sr: int, handle_s: float = 1.0) -> tuple[np.ndarray, int, int]:
    """One placed library sound, rebuilt the way render_swaps placed it (its
    level-matched gain and fades), plus handles either side for re-editing in
    a DAW. Returns ``(audio, pre, n)``: the placed region is
    ``audio[:, pre:pre + n]``. Handles keep the gain but not the fades, so a
    clip that's lengthened plays on at the same level."""
    n = int(round(p["length"] * sr))
    hs = int(round(handle_s * sr))
    fid = int(p["file_id"])
    if p.get("read_dur"):
        # The render's own read, so the placed samples match exactly; the
        # head handle comes from just before it.
        main_read = load_candidate(fid, float(p["read_start"]), float(p["read_dur"]))
        off = int(p["read_offset"])
        before = min(hs - min(hs, off), int(max(0.0, float(p["read_start"])) * sr))
        head = (load_candidate(fid, float(p["read_start"]) - before / sr, before / sr)[:, -before:]
                if before > 0 else main_read[:, :0])
        lo = max(0, off - hs)
        if head.shape[0] != main_read.shape[0]:
            head = np.repeat(head.mean(axis=0, keepdims=True), main_read.shape[0], axis=0)
        seg = np.concatenate([head, main_read[:, lo:off + n + hs]], axis=1)
        pre = head.shape[1] + (off - lo)
    else:                       # placements from before read_* were recorded
        pre_s = min(handle_s, max(0.0, float(p["cand_start"])))
        seg = load_candidate(fid, float(p["cand_start"]) - pre_s, pre_s + p["length"] + handle_s)
        pre = int(round(pre_s * sr))
    if seg.shape[0] != channels:
        seg = np.repeat(seg.mean(axis=0, keepdims=True), channels, axis=0)
    main = max(0, min(n, seg.shape[1] - pre))
    env = np.ones(seg.shape[1], np.float32)
    env[pre:pre + main] = _fade(main, int(FADE_IN_S * sr), int(FADE_OUT_S * sr))
    return (seg * (10 ** (float(p["gain_db"]) / 20)) * env[None, :]).astype(np.float32), pre, main
