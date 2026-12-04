"""M4: loudness meter against the BS.1770 reference, limiter, mixer, mux, export."""

from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile as sf

from dammit.core.mix.loudness import integrated_lufs, limit, true_peak_db
from dammit.core.mix.mixer import MixSettings, duck_gain, mix
from dammit.core.mix.mux import mux_audio, video_duration

SR = 48000


def tone(seconds=5.0, amp=1.0, freq=997.0):
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def make_video(path, seconds=2.0, fps=24, with_audio=True):
    """A tiny mpeg4 clip (with a 440 Hz AAC track) to mux into."""
    import av

    with av.open(str(path), "w") as c:
        v = c.add_stream("mpeg4", rate=fps)
        v.width, v.height, v.pix_fmt = 64, 48, "yuv420p"
        a = c.add_stream("aac", rate=SR, layout="stereo") if with_audio else None
        for i in range(int(seconds * fps)):
            img = np.full((48, 64, 3), (i * 7) % 255, np.uint8)
            for p in v.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                c.mux(p)
        for p in v.encode(None):
            c.mux(p)
        if a is not None:
            x = np.stack([tone(seconds, 0.2, 440.0)] * 2)
            fs = a.codec_context.frame_size or 1024
            for i in range(0, x.shape[1], fs):
                fr = av.AudioFrame.from_ndarray(np.ascontiguousarray(x[:, i:i + fs]), format="fltp", layout="stereo")
                fr.sample_rate, fr.pts = SR, i
                for p in a.encode(fr):
                    c.mux(p)
            for p in a.encode(None):
                c.mux(p)


def test_bs1770_reference_tones():
    s = tone(10.0)
    assert integrated_lufs(np.stack([s, 0 * s])) == pytest.approx(-3.01, abs=0.02)   # BS.1770 §2 check
    assert integrated_lufs(np.stack([s, s])) == pytest.approx(0.0, abs=0.02)
    assert integrated_lufs(np.stack([s, s]) * 0.1) == pytest.approx(-20.0, abs=0.02)
    assert integrated_lufs(np.zeros((2, SR), np.float32)) <= -70                       # gated out


def test_limiter_ceiling():
    x = np.random.default_rng(0).normal(0, 0.4, (2, 5 * SR)).astype(np.float32)
    y, gr = limit(x, -1.0)
    assert true_peak_db(y) <= -0.99 and gr > 0
    quiet = x * 0.01
    same, gr0 = limit(quiet, -1.0)
    assert gr0 == 0 and np.allclose(same, quiet)


def test_mixer_gains_mutes_target_and_duck():
    n = 5 * SR
    dia = np.zeros((2, n), np.float32)
    dia[:, SR:2 * SR] = tone(1.0, 0.3, 300.0)
    fx = np.stack([tone(5.0, 0.1, 2000.0)] * 2)
    stems = {"dialogue": dia, "effects": fx}
    out, post, rep = mix(stems, MixSettings(target_lufs=-16.0), SR)
    assert rep["lufs"] == pytest.approx(-16.0, abs=0.3) and rep["true_peak_db"] <= -0.99
    # stems carry stem + loudness gain: they sum back to the pre-limiter mix
    if rep["limiter_gr_db"] == 0:
        assert np.allclose(sum(post.values()), out, atol=1e-4)
    _, post_m, _ = mix(stems, MixSettings(mutes=["effects"]), SR)
    assert np.abs(post_m["effects"]).max() == 0
    _, post_g, _ = mix(stems, MixSettings(gains_db={"effects": -6.0}), SR)
    assert np.abs(post_g["effects"]).max() == pytest.approx(0.1 * 10 ** (-6 / 20), rel=1e-3)
    src = np.stack([tone(5.0, 0.05)] * 2)
    _, _, rep_s = mix(stems, MixSettings(match_source=True), SR, source=src)
    assert rep_s["lufs"] == pytest.approx(rep_s["source_lufs"], abs=0.3)
    g = duck_gain(dia, SR, 12.0, -45.0)
    assert g[int(1.6 * SR)] == pytest.approx(10 ** (-12 / 20), abs=0.02)     # during the line
    assert g[int(4.5 * SR)] == pytest.approx(1.0, abs=0.02)                  # released after it


def test_mux_copies_video_and_fits_audio(tmp_path):
    src = tmp_path / "clip.mp4"
    make_video(src, seconds=2.0)
    dur = video_duration(src)
    assert dur == pytest.approx(2.0, abs=0.05)
    new = np.stack([tone(2.3, 0.3, 1000.0)] * 2)          # longer than the picture
    r = mux_audio(src, new, SR, tmp_path / "out.mov", codec="pcm")
    import av
    with av.open(str(src)) as a, av.open(r["path"]) as b:
        pa = [bytes(p) for p in a.demux(a.streams.video[0]) if p.dts is not None]
        pb = [bytes(p) for p in b.demux(b.streams.video[0]) if p.dts is not None]
        assert pa == pb                                    # picture bit-identical (stream copy)
        assert b.streams.audio[0].codec_context.name == "pcm_s16le"
    from dammit.core.match.media import load_media
    back = load_media(r["path"])
    assert back.shape[1] == int(round(dur * SR))           # trimmed to the picture
    assert np.corrcoef(back[0, 1000:20000], new[0, 1000:20000])[0, 1] > 0.999
    r2 = mux_audio(src, new[:, :SR], SR, tmp_path / "out.mp4", codec="aac")   # shorter: padded
    assert r2["audio_duration"] == pytest.approx(dur, abs=1e-3)


def test_export_api_with_video(tmp_path, monkeypatch):
    import importlib
    import sys
    import time

    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    cfg_dir.mkdir()
    gen = tmp_path / "fuk" / "proj" / "video_001"
    gen.mkdir(parents=True)
    make_video(gen / "generated.mp4", seconds=2.0)
    x = np.random.default_rng(1).normal(0, 0.003, (2, 2 * SR)).astype(np.float32)
    x[:, SR:SR + 4800] += tone(0.1, 0.4, 900.0)
    sf.write(gen / "generated.wav", x.T, SR, subtype="FLOAT")
    (cfg_dir / "defaults.json").write_text(json.dumps({
        "index_dir": str(tmp_path / "index"), "models_root": "",
        "match": {"source_roots": [str(tmp_path / "fuk")]}}))
    monkeypatch.setenv("DAMMIT_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("DAMMIT_DATA_DIR", str(data_dir))
    for mod in [m for m in sys.modules if m.startswith("dammit.")]:
        del sys.modules[mod]
    server = importlib.import_module("dammit.ui.dammit_web_server")
    from fastapi.testclient import TestClient

    def wait(c, jid):
        for _ in range(400):
            rec = c.get(f"/api/status/{jid}").json()
            if rec["status"] in ("complete", "failed", "cancelled"):
                return rec
            time.sleep(0.05)
        raise AssertionError("job did not finish")

    try:
        with TestClient(server.app) as c:
            src = c.get("/api/match/sources").json()["sources"][0]
            assert src["kind"] == "sidecar"
            rec = wait(c, c.post("/api/match/analyze", json={"source": {"kind": "av", "id": src["id"]}}).json()["job_id"])
            sid = rec["outputs"]["session"]
            sess = c.get("/api/mix/sessions").json()["sessions"]
            assert sess[0]["id"] == sid and sess[0]["has_video"]
            meters = c.get(f"/api/mix/sessions/{sid}/analyze?render=0").json()
            assert "source" in meters and "effects" in meters
            rec = wait(c, c.post(f"/api/mix/sessions/{sid}/export", json={
                "render": 0, "target": "web", "write_to_source": True}).json()["job_id"])
            assert rec["status"] == "complete", rec["error"]
            e = rec["outputs"]["export"]
            assert e["report"]["lufs"] == pytest.approx(-16.0, abs=0.5)
            assert "video.mp4" in e["files"] and "mix.wav" in e["files"]
            assert (gen / "generated_dammit.mp4").exists() and (gen / "generated_dammit.wav").exists()
            assert (gen / "generated.mp4").exists()                         # FUK's own file untouched
            r = c.get(f"/api/mix/sessions/{sid}/exports/1/video.mp4")
            assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
            assert c.get(f"/api/mix/sessions/{sid}/exports/1/..%2F..%2Fsession.json").status_code == 404
            assert c.get(f"/api/mix/sessions/{sid}/exports/1/export.json").status_code == 404
            assert len(c.get(f"/api/mix/sessions/{sid}/exports").json()["exports"]) == 1
    finally:
        server.library.catalog.close()
        for mod in [m for m in sys.modules if m.startswith("dammit.")]:
            del sys.modules[mod]
