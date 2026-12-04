"""ITU-R BS.1770-4 loudness, true peak, and a lookahead peak limiter.

Implemented here rather than via pyloudnorm, to avoid pulling in scipy for
two biquads: the K-weighting filters run through torchaudio's C++ ``lfilter``.
Everything in DAMMIT is 48 kHz by this point, and the K-weighting
coefficients below are the standard's published 48 kHz values. Other rates
are resampled first.

- Integrated loudness: 400 ms blocks, 75 % overlap; absolute gate −70 LUFS,
  then relative gate −10 LU below the ungated mean (BS.1770-4 §2).
- True peak: 4× oversampled sample peak, the standard's informative method,
  in dBTP.
- Limiter: the gain each sample needs, min-filtered over a window twice the
  lookahead, then box-smoothed over one lookahead. The smoothed gain is never
  above what any sample within reach needs, so peaks are caught before they
  happen. That's attack. Release is the same box, so it recovers over the
  lookahead time. A final true-peak check trims any residue from the
  oversampled view.
"""

from __future__ import annotations

import math

import numpy as np

SR = 48000
# BS.1770-4 Table 1 / 2: stage 1 (high shelf), stage 2 (RLB high-pass), 48 kHz.
_SHELF_B = (1.53512485958697, -2.69169618940638, 1.19839281085285)
_SHELF_A = (1.0, -1.69065929318241, 0.73248077421585)
_HPF_B = (1.0, -2.0, 1.0)
_HPF_A = (1.0, -1.99004745483398, 0.99007225036621)
ABS_GATE = -70.0
REL_GATE = -10.0
SILENCE = -120.0


def _t(x: np.ndarray):
    import torch
    return torch.from_numpy(np.ascontiguousarray(x, dtype=np.float64))


def k_weight(x: np.ndarray, sr: int = SR) -> np.ndarray:
    """[C, T] → K-weighted [C, T] (float64)."""
    import torch
    import torchaudio

    t = _t(x)
    if sr != SR:
        t = torchaudio.functional.resample(t, sr, SR)
    for b, a in ((_SHELF_B, _SHELF_A), (_HPF_B, _HPF_A)):
        t = torchaudio.functional.lfilter(t, torch.tensor(a, dtype=torch.float64),
                                          torch.tensor(b, dtype=torch.float64), clamp=False)
    return t.numpy()


def integrated_lufs(x: np.ndarray, sr: int = SR) -> float:
    """Integrated loudness (LUFS) of [C, T]. Channel weights 1.0: mono/stereo, no surrounds."""
    if x.ndim == 1:
        x = x[None, :]
    y = k_weight(x[:2], sr)
    fs = SR
    block, hop = int(0.4 * fs), int(0.1 * fs)
    if y.shape[1] < block:
        z = (y ** 2).mean(axis=1).sum()
        return -0.691 + 10 * math.log10(z) if z > 0 else SILENCE
    n = 1 + (y.shape[1] - block) // hop
    # mean square per block per channel, via a cumulative sum (fast for long files)
    cs = np.concatenate([np.zeros((y.shape[0], 1)), np.cumsum(y ** 2, axis=1)], axis=1)
    starts = np.arange(n) * hop
    z = (cs[:, starts + block] - cs[:, starts]) / block            # [C, n]
    zsum = z.sum(axis=0)
    with np.errstate(divide="ignore"):
        lk = -0.691 + 10 * np.log10(np.maximum(zsum, 1e-30))
    gated = zsum[lk > ABS_GATE]
    if gated.size == 0:
        return SILENCE
    rel = -0.691 + 10 * math.log10(gated.mean()) + REL_GATE
    final = zsum[(lk > ABS_GATE) & (lk > rel)]
    if final.size == 0:
        return SILENCE
    return -0.691 + 10 * math.log10(final.mean())


def true_peak_db(x: np.ndarray, sr: int = SR) -> float:
    import torchaudio

    t = _t(x.astype(np.float32)).float()
    up = torchaudio.functional.resample(t, sr, sr * 4)
    peak = float(up.abs().max()) if up.numel() else 0.0
    return 20 * math.log10(peak) if peak > 0 else SILENCE


def sample_peak_db(x: np.ndarray) -> float:
    p = float(np.abs(x).max()) if x.size else 0.0
    return 20 * math.log10(p) if p > 0 else SILENCE


def limit(x: np.ndarray, ceiling_db: float = -1.0, sr: int = SR, lookahead_s: float = 0.003,
          ) -> tuple[np.ndarray, float]:
    """Peak-limit [C, T] to ``ceiling_db`` (true peak). Returns (limited, max gain reduction dB)."""
    import torch
    import torch.nn.functional as F

    ceiling = 10 ** (ceiling_db / 20)
    peak = np.abs(x).max(axis=0)
    need = np.minimum(1.0, ceiling / np.maximum(peak, 1e-12)).astype(np.float32)
    if need.min() >= 1.0:
        out = x
        gr = 0.0
    else:
        la = max(1, int(lookahead_s * sr))
        g = torch.from_numpy(need)[None, None, :]
        g = -F.max_pool1d(-g, kernel_size=2 * la + 1, stride=1, padding=la)
        g = F.avg_pool1d(F.pad(g, (la // 2, la - la // 2), mode="replicate"), kernel_size=la + 1, stride=1)
        g = g[0, 0, :x.shape[1]].numpy()
        out = x * g[None, :]
        gr = float(-20 * math.log10(max(g.min(), 1e-6)))
    # inter-sample residue: scale down whatever the oversampled peak still exceeds
    tp = true_peak_db(out, sr)
    if tp > ceiling_db:
        out = out * (10 ** ((ceiling_db - tp) / 20))
        gr += tp - ceiling_db
    return out.astype(np.float32), round(gr, 2)
