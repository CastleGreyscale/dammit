"""Sound-event detection on the effects stem.

Energy segmentation with hysteresis, then splitting at strong onsets. It's
plain numpy, because the signal here is simple: a generated track's effects
stem is mostly silence-ish floor with discrete events on top.

1. RMS envelope, 20 ms frames at a 10 ms hop, in dB.
2. Noise floor = 20th percentile. Open at floor + ``margin_db``, close
   ``hysteresis_db`` lower. The open threshold never sits more than
   ``range_db`` below the loudest frame, so a near-silent track doesn't turn
   its noise into events.
3. Merge gaps shorter than ``min_gap``; drop events shorter than ``min_dur``.
4. Inside an event, a rise of ``onset_db`` within 30 ms starts a new event:
   footsteps, or a door slam followed by its latch.
5. Each event's onset is pulled back to where the envelope first rises out of
   the floor, so a swapped sound is aligned to the true attack, not to the
   threshold crossing.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

HOP_S = 0.01
FRAME_S = 0.02


@dataclass
class Event:
    start: float          # onset (s): where the attack begins
    end: float            # where the envelope falls back below the close threshold
    peak_t: float
    peak_db: float
    rms_db: float

    @property
    def duration(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict:
        d = asdict(self)
        return {k: round(v, 4) if isinstance(v, float) else v for k, v in d.items()}


def envelope_db(x: np.ndarray, sr: int) -> np.ndarray:
    mono = x.mean(axis=0) if x.ndim == 2 else x
    hop, frame = int(HOP_S * sr), int(FRAME_S * sr)
    n = max(0, 1 + (len(mono) - frame) // hop)
    if n == 0:
        return np.full(1, -120.0)
    idx = np.arange(frame)[None, :] + hop * np.arange(n)[:, None]
    rms = np.sqrt((mono[idx] ** 2).mean(axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-9)


def detect_events(x: np.ndarray, sr: int, margin_db: float = 12.0, hysteresis_db: float = 4.0,
                  range_db: float = 45.0, min_dur: float = 0.06, min_gap: float = 0.12,
                  onset_db: float = 9.0, max_events: int = 400) -> list[Event]:
    env = envelope_db(x, sr)
    if env.max() < -80:
        return []
    floor = float(np.percentile(env, 20))
    top = float(np.percentile(env, 99.8))
    open_thr = max(floor + margin_db, top - range_db)
    close_thr = open_thr - hysteresis_db

    # 2. hysteresis segmentation
    segs: list[list[int]] = []
    active, s0 = False, 0
    for i, v in enumerate(env):
        if not active and v >= open_thr:
            active, s0 = True, i
        elif active and v < close_thr:
            segs.append([s0, i])
            active = False
    if active:
        segs.append([s0, len(env)])

    # 3. merge short gaps, drop short events
    gap = int(round(min_gap / HOP_S))
    merged: list[list[int]] = []
    for s, e in segs:
        if merged and s - merged[-1][1] <= gap:
            merged[-1][1] = e
        else:
            merged.append([s, e])

    # 4. split at strong onsets
    rise = np.zeros_like(env)
    rise[3:] = env[3:] - env[:-3]
    split: list[list[int]] = []
    for s, e in merged:
        cuts = [s]
        i = s + gap
        while i < e - 1:
            if rise[i] >= onset_db and env[i] >= open_thr and rise[i] == rise[max(s, i - 3):i + 4].max():
                cuts.append(max(i - 2, cuts[-1] + 1))
                i += gap
            else:
                i += 1
        cuts.append(e)
        split.extend([cuts[k], cuts[k + 1]] for k in range(len(cuts) - 1))

    events: list[Event] = []
    min_frames = int(round(min_dur / HOP_S))
    rel = floor + 3.0
    for s, e in split:
        if e - s < min_frames:
            continue
        # 5. pull the onset back to where it leaves the floor, but not past the previous event
        lo = events[-1].end / HOP_S if events else 0
        k = s
        while k > lo and k > s - 10 and env[k - 1] > rel and env[k - 1] < env[k]:
            k -= 1
        seg = env[s:e]
        p = s + int(np.argmax(seg))
        lin = 10 ** (seg / 20)
        events.append(Event(
            start=k * HOP_S, end=min(e * HOP_S + FRAME_S, x.shape[-1] / sr),
            peak_t=p * HOP_S, peak_db=float(env[p]),
            rms_db=float(20 * np.log10(np.sqrt((lin ** 2).mean()) + 1e-9)),
        ))
        if len(events) >= max_events:
            break
    return events
