"""AAF / EDL export of a match render (core/mix/interchange.py).

Runs the real MatchService.render on a synthetic session (a fake library and
a fake generator, so no GPU, models or index), then checks that the AAF's
tracks sum back to the render, that its file reads back with the expected
layout, and that the EDL is well formed.
"""

from __future__ import annotations

import re

import numpy as np
import pytest

from dammit.core.match.service import MatchService
from dammit.core.match.session import SessionStore
from dammit.core.mix.interchange import (
    InterchangeError,
    render_tracks,
    write_aaf,
    write_edl,
)
from dammit.core.task import TaskContext

SR = 48000
DUR = 4.0


def _library():
    """file_id -> 20 s of stereo noise at SR; load_candidate slices it."""
    rng = np.random.default_rng(1)
    files = {fid: (0.2 * rng.standard_normal((2, 20 * SR))).astype(np.float32) for fid in (1, 2, 3)}

    def load(fid: int, start: float, dur: float) -> np.ndarray:
        x = files[fid]
        a = int(round(start * SR))
        pad = max(0, -a)
        seg = x[:, max(0, a):max(0, a) + int(round(dur * SR)) - pad]
        return np.pad(seg, ((0, 0), (pad, 0))) if pad else seg

    return load


def _session_and_render(tmp_path, generate: bool = True):
    store = SessionStore(tmp_path / "matches")
    sid = store.new_id()
    rng = np.random.default_rng(2)
    n = int(DUR * SR)
    effects = (0.05 * rng.standard_normal((2, n))).astype(np.float32)
    for t in (0.5, 1.6, 2.6):                        # three hits on a quiet floor
        a = int(t * SR)
        effects[:, a:a + SR // 5] += 0.5
    dialogue = (0.02 * rng.standard_normal((2, n))).astype(np.float32)
    store.write_audio(sid, "effects", effects, SR)
    store.write_audio(sid, "dialogue", dialogue, SR)
    store.write_audio(sid, "source", effects + dialogue, SR)

    def cand(fid):
        return {"file_id": fid, "match_t": 2.0, "score": 1.0}

    events = [
        {"id": 0, "start": 0.5, "end": 0.7, "candidates": [cand(1)],
         "decision": {"mode": "swap", "file_id": 1, "match_t": 2.0}},
        {"id": 1, "start": 1.6, "end": 1.8, "candidates": [cand(2)],
         "decision": {"mode": "generate" if generate else "swap", "file_id": 2, "match_t": 3.0}},
        {"id": 2, "start": 2.6, "end": 2.8, "candidates": [], "decision": {"mode": "mute"}},
    ]
    session = {"id": sid, "created_at": 0, "source": {"kind": "upload", "name": "clip.mp4"},
               "duration": DUR, "sample_rate": SR, "separated": True, "events": events,
               "bed": {"decision": {"mode": "swap", "file_id": 3, "match_t": 1.0, "blend": "replace"}},
               "renders": []}
    store.save(session)

    load = _library()
    svc = MatchService.__new__(MatchService)
    svc.cfg = {"match": {"tail_s": 0.5}}
    svc.store = store
    svc._load_candidate = load

    def fake_generate(fx, gen_events, ctx):               # a "take": the region, quieter
        out = []
        for ev in gen_events:
            a, b = int((ev["start"] - 0.2) * SR), int((ev["end"] + 0.4) * SR)
            fx[:, a:b] = fx[:, a:b] * 0.3
            out.append({"event": ev["id"], "prompt": "p", "seed": 1, "strength": 0.4,
                        "crop": [a / SR, b / SR], "start": a / SR, "length": (b - a) / SR})
        return out

    svc._generate_events = fake_generate
    svc.render(sid, TaskContext())
    return svc, store.get(sid), load


def _tracks(svc, session, load, handle_s=0.25):
    return render_tracks(session, None,
                         read_audio=lambda name: svc.store.read_audio(session["id"], name)[0],
                         load_candidate=load, file_name=lambda fid: f"/lib/BOOM/file{fid}.wav",
                         handle_s=handle_s)


def _sum(tracks, n):
    out = np.zeros((2, n), np.float32)
    for name, clips in tracks:
        if name == "Dialogue":
            continue
        for c in clips:
            out[:, c.start:c.start + c.length] += c.audio[:, c.offset:c.offset + c.length]
    return out


def test_aaf_tracks_sum_to_the_render(tmp_path):
    svc, session, load = _session_and_render(tmp_path)
    rec = session["renders"][-1]
    assert rec["parts"]["orig"] and rec["parts"]["bed"] and rec["parts"]["gen"]
    tracks = _tracks(svc, session, load)
    names = [t for t, _ in tracks]
    assert names[:3] == ["Dialogue", "FX original", "Bed"] and names[-1] == "Generated"
    assert any(t.startswith("Swaps") for t in names)

    fx = svc.store.read_audio(session["id"], rec["fx"])[0]
    total = _sum(tracks, fx.shape[1])
    # Library sounds are rebuilt from their placements (gain rounded to
    # 0.01 dB): equal to the render within that.
    assert np.abs(total - fx).max() < 2e-3 * max(1.0, float(np.abs(fx).max()))

    swaps = {c.name: c for t, cs in tracks if t.startswith("Swaps") for c in cs}
    assert set(swaps) == {"file1", "file2"}
    assert swaps["file1"].offset > 0                   # a handle before the placed region
    # file2 is the generate event's swap: silent under its take, only its
    # tail past the take is heard (as in the render).
    gen = rec["generated"][0]
    c = swaps["file2"]
    take_end = int(round((gen["start"] + gen["length"]) * SR))
    placed = c.audio[:, c.offset:c.offset + c.length]
    assert not np.any(placed[:, :take_end - c.start]) and np.any(placed[:, take_end - c.start:])


def test_aaf_file_reads_back(tmp_path):
    import aaf2

    svc, session, load = _session_and_render(tmp_path)
    tracks = _tracks(svc, session, load)
    info = write_aaf(tracks, tmp_path / "edit.aaf", "DAMMIT test")
    assert info["clips"] == sum(len(c) for _, c in tracks)
    with aaf2.open(str(tmp_path / "edit.aaf"), "r") as f:
        comp = next(f.content.compositionmobs())
        slots = {s.name: s for s in comp.slots}
        assert {"Dialogue L", "Dialogue R", "FX original L", "Bed R", "Swaps L", "Generated L"} <= set(slots)
        assert all(s.edit_rate == SR for s in comp.slots)          # sample-accurate timeline
        swap = next(c for t, cs in tracks if t == "Swaps" for c in cs)
        comps = list(slots["Swaps L"].segment.components)
        assert type(comps[0]).__name__ == "Filler" and comps[0].length == swap.start
        assert comps[1].start == swap.offset and comps[1].length == swap.length
        assert len(list(f.content.essencedata)) == 2 * info["clips"]   # L + R per clip, embedded


def test_edl_lists_library_sounds_and_bed(tmp_path):
    _svc, session, _load = _session_and_render(tmp_path, generate=False)
    info = write_edl(session, None, tmp_path / "edit.edl", title="DAMMIT test", fps=24,
                     file_path=lambda fid: f"/lib/BOOM/file{fid}.wav", file_duration=lambda fid: 20.0)
    text = (tmp_path / "edit.edl").read_text()
    events = re.findall(r"^(\d{3})  AX\s+(A\d?)\s+C\s+(\S+) (\S+) (\S+) (\S+)$", text, re.MULTILINE)
    assert info["events"] == len(events) == 3            # two library sounds + the bed
    assert {e[1] for e in events} == {"A", "A3"}
    assert "* SOURCE FILE: /lib/BOOM/file1.wav" in text and "* FROM CLIP NAME: file3.wav" in text
    bed = next(e for e in events if e[1] == "A3")
    assert bed[4] == "00:00:00:00" and bed[2] == "00:00:01:00"    # record 0, source in at 1 s


def test_old_renders_say_render_again(tmp_path):
    session = {"renders": [{"n": 1, "fx": "render-1-fx"}]}
    with pytest.raises(InterchangeError, match="render it again"):
        render_tracks(session, 1, read_audio=None, load_candidate=None, file_name=None)
