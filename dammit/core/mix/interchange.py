"""Hand a match render to a sound editor: AAF (embedded audio) and EDL.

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

The EDL (CMX 3600) is a cut list of the library sounds and the bed, pointing
at the original library files (file name and path in the standard comments)
at the source video's frame rate. Positions round to frames; levels, fades,
handles and generated takes are only in the AAF.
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
        raise InterchangeError(f"Render {rec['n']} was made before AAF/EDL export existed: "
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


# ── EDL ──────────────────────────────────────────────────────────────────────

def _tc(seconds: float, fps: int) -> str:
    f = max(0, int(round(seconds * fps)))
    return f"{f // (3600 * fps):02d}:{f // (60 * fps) % 60:02d}:{f // fps % 60:02d}:{f % fps:02d}"


def write_edl(session: dict[str, Any], render: int | None, path: Path, *, title: str,
              fps: float, file_path: Callable[[int], str | None],
              file_duration: Callable[[int], float | None]) -> dict:
    """CMX 3600 cut list of the render's library sounds (A1/A2) and bed (A3)."""
    rec = _render(session, render)
    rate = max(1, int(round(fps)))
    events = session.get("events", [])
    gen_ids = {g["event"] for g in rec.get("generated") or []}

    items = []      # (track, record in s, record out s, source in s, file_id, note)
    swaps = []
    for p in rec.get("placements") or []:
        ev = events[p["event"]] if p["event"] < len(events) else {}
        if ev.get("id") in gen_ids:
            continue
        swaps.append(p)
    lanes: list[list[dict]] = []
    for p in sorted(swaps, key=lambda p: p["offset"]):
        lane = next((ln for ln in lanes if ln[-1]["offset"] + ln[-1]["length"] <= p["offset"] + 1e-9), None)
        (lanes.append([p]) if lane is None else lane.append(p))
    for i, lane in enumerate(lanes[:2]):
        for p in lane:
            items.append(("A" if i == 0 else "A2", p["offset"], p["offset"] + p["length"],
                          p["cand_start"], p["file_id"], f"GAIN {p['gain_db']:+.1f} dB"))
    dropped = sum(len(ln) for ln in lanes[2:])

    bed, bed_d = rec.get("bed") or {}, rec.get("bed_decision") or {}
    if bed.get("file_id") is not None:
        total = float(session.get("duration") or 0)
        start = float(bed_d.get("match_t", 0.0))
        dur = file_duration(bed["file_id"])
        span = (dur - start) if dur and dur > start else total
        t = 0.0
        while t < total - 1e-6:                    # the loop's seams become cuts
            seg = min(span, total - t)
            items.append(("A3", t, t + seg, start, bed["file_id"], f"BED, GAIN {bed.get('gain_db', 0):+.1f} dB"))
            t += seg
            if span <= 0:
                break

    lines = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""]
    for num, (track, r_in, r_out, s_in, fid, note) in enumerate(
            sorted(items, key=lambda x: (x[1], x[0])), 1):
        src = file_path(fid) or f"library file {fid}"
        lines.append(f"{num:03d}  AX       {track:<5} C        "
                     f"{_tc(s_in, rate)} {_tc(s_in + (r_out - r_in), rate)} {_tc(r_in, rate)} {_tc(r_out, rate)}")
        lines.append(f"* FROM CLIP NAME: {Path(src).name}")
        lines.append(f"* SOURCE FILE: {src}")
        lines.append(f"* DAMMIT: {note}")
        lines.append("")
    if gen_ids:
        lines.append("* NOTE: generated takes are in the AAF only.")
    if dropped:
        lines.append(f"* NOTE: {dropped} overlapping library sound(s) need more than two tracks: "
                     "they're in the AAF only.")
    tmp = Path(path).with_name(f".{Path(path).name}.dammit-part")
    tmp.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    tmp.replace(path)
    return {"events": len(items), "fps": rate}
