"""Hand a match render to a sound editor as an AAF, with the audio embedded.

AAF is what Pro Tools and Resolve/Fairlight import: one file holding every
clip, laid out on tracks the way DAMMIT built the render, so the editor can
keep working on it instead of starting from a flattened stem. Tracks:

    Dialogue        the separated dialogue stem (when the session separated)
    FX original     the original effects as the render left them: ducked
                    under each replace, muted events faded out
    Bed             the swapped bed, crossfade-looped and levelled
    Swaps 1..n      one clip per library sound, at its placed position and
                    level, with handles either side (packed so clips on a
                    track never overlap)
    Generated       LTX-2.5 takes, each replacing everything under it

Played together the tracks sum to the render (the library sounds are
rebuilt from their placements, so to within resampling at their edges).
They're at the render's levels, before the Mix tab's stem gains, ducking and
loudness: the AAF is the edit, and the editor does their own mix.

Audio is embedded as 24-bit 48 kHz, one mono channel per AAF track (the
Avid layout: a stereo clip is a left and a right track). The timeline runs at
48 kHz, so every position is sample-accurate.

(An EDL was tried and dropped: it can't carry audio, so it only conforms
where the editor already has the same library in their media pool, and the
AAF covers everything it would.)
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from dammit.core.match.render import mute_curve, placement_audio

SR = 48000


class InterchangeError(Exception):
    """The render can't be exported (e.g. it predates the export)."""


@dataclass
class Clip:
    """``audio[:, offset:offset + length]`` plays at timeline sample ``start``;
    anything outside that range is handle."""
    name: str
    start: int
    audio: np.ndarray
    offset: int
    length: int

    @property
    def end(self) -> int:
        return self.start + self.length


def _render(session: dict[str, Any], n: int | None) -> dict[str, Any]:
    renders = session.get("renders") or []
    rec = next((r for r in renders if r["n"] == n), None) if n else (renders[-1] if renders else None)
    if rec is None:
        raise InterchangeError("No render to export: render the match first.")
    if not rec.get("parts"):
        raise InterchangeError(f"Render {rec['n']} was made before AAF export existed: "
                               "render it again in the Match tab, then export.")
    return rec


def _pack(clips: list[Clip]) -> list[list[Clip]]:
    """Fewest tracks with no overlaps on any (first fit, by start)."""
    lanes: list[list[Clip]] = []
    for c in sorted(clips, key=lambda c: c.start):
        lane = next((ln for ln in lanes if ln[-1].end <= c.start), None)
        if lane is None:
            lanes.append([c])
        else:
            lane.append(c)
    return lanes


def render_tracks(session: dict[str, Any], render: int | None, *, read_audio: Callable,
                  load_candidate: Callable, file_name: Callable[[int], str],
                  handle_s: float = 1.0, sr: int = SR) -> list[tuple[str, list[Clip]]]:
    """[(track name, clips)] for an AAF of one render.

    ``read_audio(name)`` reads a session stem ([ch, samples] at ``sr``);
    ``load_candidate(file_id, start_s, dur_s)`` reads library audio at ``sr``;
    ``file_name(file_id)`` names a library file.
    """
    rec = _render(session, render)
    parts = rec["parts"]
    tracks: list[tuple[str, list[Clip]]] = []

    def whole(name: str, stem: str | None) -> None:
        if not stem:
            return
        x = read_audio(stem)
        if x.size and float(np.abs(x).max()) > 1e-6:
            tracks.append((name, [Clip(name, 0, x, 0, x.shape[1])]))

    if session.get("separated"):
        whole("Dialogue", "dialogue")
    whole("FX original", parts.get("orig"))
    whole("Bed", parts.get("bed"))

    # Library sounds, silenced where the render muted an event or a generated
    # take replaced everything (a generate event's own swap included: only
    # its tail past the take is still heard).
    channels = read_audio(rec["fx"]).shape[0]
    gen_spans = [(int(round(g["start"] * sr)), int(round(g["length"] * sr)))
                 for g in rec.get("generated") or []]
    mutes = [(int(round(a * sr)), int(round(b * sr))) for a, b in rec.get("mutes") or []]
    swaps = []
    for p in rec.get("placements") or []:
        audio, pre, length = placement_audio(p, load_candidate, channels, sr, handle_s)
        if length <= 0:
            continue
        start = int(round(p["offset"] * sr))
        placed = audio[:, pre:pre + length]               # a view: edits land in ``audio``
        for a, b in mutes:
            lo, hi = max(a, start), min(b, start + length)
            if hi > lo:
                placed[:, lo - start:hi - start] *= mute_curve(b - a, sr)[lo - a:hi - a][None, :]
        for a, m in gen_spans:
            lo, hi = max(a, start), min(a + m, start + length)
            if hi > lo:
                placed[:, lo - start:hi - start] = 0
        if not np.any(placed):
            continue                                      # wholly under a take or a mute
        swaps.append(Clip(Path(file_name(p["file_id"])).stem, start, audio, pre, length))
    lanes = _pack(swaps)
    for i, lane in enumerate(lanes, 1):
        tracks.append((f"Swaps {i}" if len(lanes) > 1 else "Swaps", lane))

    if parts.get("gen"):
        gen = read_audio(parts["gen"])
        clips = []
        for g, (a, m) in zip(rec.get("generated") or [], gen_spans):
            clips.append(Clip(f"generated event {g['event']}", a, gen[:, a:a + m], 0, m))
        if clips:
            tracks.append(("Generated", clips))
    return tracks


def write_aaf(tracks: list[tuple[str, list[Clip]]], path: Path, title: str, sr: int = SR) -> dict:
    """Write an AAF with every clip's audio embedded. Returns a summary."""
    import aaf2
    import soundfile as sf

    path = Path(path)
    tmp_path = path.with_name(f".{path.name}.dammit-part")
    n_clips = 0
    with tempfile.TemporaryDirectory(prefix="dammit-aaf-") as tmp, aaf2.open(str(tmp_path), "w") as f:
        comp = f.create.CompositionMob(title)
        f.content.mobs.append(comp)
        for name, clips in tracks:
            channels = clips[0].audio.shape[0]
            seqs = [f.create.Sequence(media_kind="sound") for _ in range(channels)]
            pos = 0
            for c in sorted(clips, key=lambda c: c.start):
                skip = max(0, pos - c.start)            # rounding: never overlap the previous clip
                offset, length, start = c.offset + skip, c.length - skip, c.start + skip
                if length <= 0:
                    continue
                if start > pos:
                    for s in seqs:
                        s.components.append(f.create.Filler("sound", start - pos))
                master = f.create.MasterMob(c.name)
                f.content.mobs.append(master)
                for k, s in enumerate(seqs):
                    wav = Path(tmp) / f"{n_clips}_{k}.wav"
                    sf.write(str(wav), np.clip(c.audio[k], -1, 1), sr, subtype="PCM_24")
                    slot = master.import_audio_essence(str(wav), sr)
                    s.components.append(master.create_source_clip(slot_id=slot.slot_id,
                                                                  start=offset, length=length))
                pos = start + length
                n_clips += 1
            for k, s in enumerate(seqs):
                ts = comp.create_timeline_slot(edit_rate=sr)
                ts.segment = s
                ts.name = f"{name} {'LR'[k]}" if channels == 2 else (
                    f"{name} {k + 1}" if channels > 2 else name)
    tmp_path.replace(path)
    return {"tracks": [name for name, _ in tracks], "clips": n_clips}
