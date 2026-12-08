"""M3 matching without a GPU: detection, swap placement, bed, sessions, service and API."""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from dammit.core.index.embed_job import run_embedding
from dammit.core.index.scanner import scan_library
from dammit.core.index.search import Searcher
from dammit.core.index.vectors import VectorStore
from dammit.core.match.events import detect_events
from dammit.core.match.render import attack_time, loop_to, render_bed, render_swaps
from dammit.core.match.session import SessionStore
from dammit.core.task import TaskContext

SR = 48000


def burst(sr, at, amp, freq=900.0, dur=0.25, n=None, ch=2):
    x = np.zeros((ch, n), np.float32)
    t = np.arange(int(dur * sr)) / sr
    b = (amp * np.sin(2 * np.pi * freq * t) * np.exp(-t / (dur / 4))).astype(np.float32)
    a = int(at * sr)
    x[:, a:a + len(b)] += b[: n - a]
    return x


def noise_floor(n, db=-60.0, seed=0):
    return (np.random.default_rng(seed).normal(0, 10 ** (db / 20), (2, n))).astype(np.float32)


# ----------------------------------------------------------------------------- detection
def test_detect_events_onsets_and_split():
    n = 4 * SR
    x = noise_floor(n) + burst(SR, 1.0, 0.3, n=n) + burst(SR, 2.0, 0.3, n=n) + burst(SR, 2.18, 0.6, n=n)
    evs = detect_events(x, SR)
    starts = [e.start for e in evs]
    assert len(evs) == 3, starts
    assert abs(starts[0] - 1.0) < 0.02 and abs(starts[1] - 2.0) < 0.02 and abs(starts[2] - 2.18) < 0.03
    assert all(e.end > e.start for e in evs)
    assert detect_events(np.zeros((2, SR), np.float32), SR) == []


# ----------------------------------------------------------------------------- render
def test_attack_time():
    seg = burst(SR, 0.37, 0.5, n=SR)
    assert abs(attack_time(seg, SR) - 0.37) < 0.015


def test_render_swap_aligns_and_levels():
    n = 3 * SR
    fx = noise_floor(n, -70) + burst(SR, 1.0, 0.1, n=n)
    cand = burst(SR, 0.37, 0.5, freq=500.0, n=2 * SR)             # library file: attack at 0.37 s

    def load(fid, start, dur):
        a = max(0, int(start * SR))
        return cand[:, a:a + int(dur * SR)]

    ev = {"id": 0, "start": 1.0, "end": 1.25, "candidates": [{"file_id": 7, "match_t": 0.0}],
          "decision": {"mode": "swap", "file_id": 7, "match_t": 0.0}}
    out, places = render_swaps(fx, SR, [ev], load, tail_s=0.5)
    assert len(places) == 1 and places[0].file_id == 7
    peak_t = np.argmax(np.abs(out[0])) / SR
    orig_peak_t = np.argmax(np.abs(fx[0])) / SR
    assert abs(peak_t - orig_peak_t) < 0.015                     # attack lands on the event
    span = slice(int(1.0 * SR), int(1.25 * SR))
    rms = lambda a: np.sqrt((a ** 2).mean())
    assert abs(20 * np.log10(rms(out[:, span]) / rms(fx[:, span]))) < 1.5
    # replace: the original 900 Hz burst is gone; the 500 Hz candidate is there
    spec = np.abs(np.fft.rfft(out[0, span]))
    f = np.fft.rfftfreq(span.stop - span.start, 1 / SR)
    assert f[np.argmax(spec)] == pytest.approx(500, abs=20)
    # keep: untouched
    ev["decision"] = {"mode": "keep"}
    same, _ = render_swaps(fx, SR, [ev], load)
    assert np.array_equal(same, fx)


def test_loop_and_bed():
    x = np.random.default_rng(3).normal(0, 0.1, (2, SR)).astype(np.float32)
    y = loop_to(x, int(3.5 * SR), SR, xfade_s=0.2)
    assert y.shape == (2, int(3.5 * SR))
    n = 4 * SR
    fx = noise_floor(n, -40) + burst(SR, 2.0, 0.4, n=n)
    amb = np.random.default_rng(4).normal(0, 0.05, (2, 10 * SR)).astype(np.float32)
    bed = {"decision": {"mode": "swap", "file_id": 1, "match_t": 0.0}}
    events = [{"start": 2.0, "end": 2.3}]
    layer, mask, info = render_bed(fx, SR, bed, events, lambda fid, s, d: amb[:, int(s * SR):int((s + d) * SR)])
    assert layer.shape == fx.shape and info["blend"] == "replace"
    assert mask[int(0.5 * SR)] == 0 and mask[int(2.15 * SR)] == pytest.approx(1.0)
    floor_rms = np.sqrt((fx[:, :int(1.9 * SR)] ** 2).mean())
    assert abs(20 * np.log10(np.sqrt((layer[:, SR:int(1.9 * SR)] ** 2).mean()) / floor_rms)) < 1.5


def test_session_store_rejects_bad_names(tmp_path):
    st = SessionStore(tmp_path)
    sid = st.new_id()
    st.write_audio(sid, "source", np.zeros((2, 10), np.float32), SR)
    assert st.audio_path(sid, "source").exists()
    for bad in ("../x", "render-1-evil", "session", "source.wav"):
        with pytest.raises(KeyError):
            st.audio_path(sid, bad)
    with pytest.raises(KeyError):
        st.dir_of("../../etc")


# ----------------------------------------------------------------------------- service
class _Holder:
    def __init__(self, emb):
        self.emb = emb
        self.model_id = emb.model_id

    def get(self):
        return self.emb


@pytest.fixture
def match_env(tmp_path, monkeypatch, catalog, cfg, ucs, library, fake_embedder):
    # Other tests purge and re-import dammit.*; patch the module the service will import now.
    import importlib
    live_inputs = importlib.import_module("dammit.core.engines.inputs")
    monkeypatch.setattr(live_inputs, "uploads_dir", lambda: tmp_path / "uploads")
    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    scan_library(catalog, cfg, TaskContext(), ucs)
    run_embedding(catalog, fake_embedder, cfg, tmp_path / "index", TaskContext(), num_workers=0)
    store = VectorStore(catalog, fake_embedder.model_id, device="cpu")
    holder = _Holder(fake_embedder)
    lib = SimpleNamespace(catalog=catalog, store=store, embedders=holder,
                          searcher=Searcher(catalog, cfg, holder, store))
    cfg["match"] = {"sessions_dir": str(tmp_path / "matches"), "candidates": 3}
    gen = SimpleNamespace(store=SimpleNamespace(get=lambda i: {}), models={})
    from dammit.core.match.service import MatchService
    svc = MatchService(cfg, lib, gen)
    # a scratch track: two 440 Hz hits (the fake embedder hears pitch)
    n = 3 * SR
    x = noise_floor(n, -65) + burst(SR, 0.8, 0.3, freq=440.0, n=n) + burst(SR, 1.9, 0.3, freq=440.0, n=n)
    clip = tmp_path / "scratch.wav"
    sf.write(clip, x.T, SR, subtype="FLOAT")
    token = live_inputs.save_upload(clip.read_bytes(), "scratch.wav")
    return svc, token


def test_service_analyze_decide_render(match_env):
    svc, token = match_env
    s = svc.analyze({"kind": "upload", "id": token, "name": "scratch.wav"}, {"separate": True}, TaskContext())
    assert not s["separated"]                                     # no demucs weights in tests
    assert len(s["events"]) == 2 and s["bed"]["kind"] == "bed"
    ev = s["events"][0]
    assert ev["candidates"] and ev["ucs"]
    c = ev["candidates"][0]
    s = svc.decide(s["id"], ev["id"], {"mode": "swap", "file_id": c["file_id"], "match_t": c["match_t"]})
    with pytest.raises(ValueError):
        svc.decide(s["id"], ev["id"], {"mode": "swap"})              # no candidate
    with pytest.raises(ValueError):
        svc.decide(s["id"], -1, {"mode": "generate", "file_id": 1})  # the bed can't generate
    s = svc.add_event(s["id"], 2.5, 2.8)
    assert len(s["events"]) == 3 and any(e.get("manual") for e in s["events"])
    s = svc.rematch(s["id"], ev["id"], text="door slam")
    assert all(cc.get("via") == "text" for cc in svc._event(s, ev["id"])["candidates"])

    out = svc.render(s["id"], TaskContext())
    r = out["render"]
    assert r["n"] == 1 and len(r["placements"]) == 1
    mix, sr = svc.store.read_audio(s["id"], "render-1-mix")
    src, _ = svc.store.read_audio(s["id"], "source")
    assert sr == SR and mix.shape[1] == src.shape[1]              # stays on the source timeline
    assert svc.store.list()[0]["renders"] == 1


def test_match_api(tmp_path, monkeypatch, library):
    import importlib
    import sys
    import time

    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    cfg_dir.mkdir()
    av_root = tmp_path / "fuk" / "proj" / "video_001"
    av_root.mkdir(parents=True)
    n = 2 * SR
    sf.write(av_root / "generated.wav", (noise_floor(n, -65) + burst(SR, 0.5, 0.3, n=n)).T, SR, subtype="FLOAT")
    (av_root / "metadata.json").write_text(json.dumps({"prompt": "a door slams in a hallway"}))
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
            srcs = c.get("/api/match/sources").json()
            assert srcs["sources"][0]["prompt"] == "a door slams in a hallway"
            assert "path" not in srcs["sources"][0]                  # never sent to the client
            assert srcs["describer"]["available"] is False            # refusing port, no crash
            sid_src = srcs["sources"][0]["id"]
            # FUK's "Send to DAMMIT": the clip's video or its sidecar both find
            # the listed source; a path outside the roots is refused, unread.
            for sent in (av_root / "generated.mp4", av_root / "generated.wav"):
                r = c.get("/api/match/sources/find", params={"path": str(sent)})
                assert r.status_code == 200 and r.json()["id"] == sid_src, r.text
                assert "path" not in r.json()
            outside = tmp_path / "elsewhere" / "clip.mp4"
            assert c.get("/api/match/sources/find", params={"path": str(outside)}).status_code == 404
            # no embeddings in this index: analysis must still work (no candidates)
            rec = wait(c, c.post("/api/match/analyze", json={"source": {"kind": "av", "id": sid_src}}).json()["job_id"])
            assert rec["status"] == "complete", rec["error"]
            sid = rec["outputs"]["session"]
            s = c.get(f"/api/match/sessions/{sid}").json()
            assert s["prompt"] == "a door slams in a hallway" and len(s["events"]) >= 1
            assert c.get(f"/api/match/sessions/{sid}/audio/source").status_code == 200
            assert c.get(f"/api/match/sessions/{sid}/audio/..%2Fsession").status_code == 404
            assert c.put(f"/api/match/sessions/{sid}/events/0/decision", json={"mode": "swap"}).status_code == 400
            assert c.put(f"/api/match/sessions/{sid}/events/99/decision", json={"mode": "keep"}).status_code == 404
            rec = wait(c, c.post(f"/api/match/sessions/{sid}/render").json()["job_id"])
            assert rec["status"] == "complete", rec["error"]
            assert c.get(f"/api/match/sessions/{sid}/audio/render-1-mix").status_code == 200
            assert len(c.get(f"/api/match/sessions/{sid}/peaks/render-1-mix?buckets=60").json()["peaks"]) == 60
            assert c.get("/api/match/sessions").json()["sessions"][0]["id"] == sid
    finally:
        server.library.catalog.close()
        for mod in [m for m in sys.modules if m.startswith("dammit.")]:
            del sys.modules[mod]


def test_fuk_render_folders_are_always_sources(tmp_path):
    """FUK publishes its project-less cache and recently opened projects'
    render folders in cuss.toml. They're Match sources even when the config
    lists other folders (older configs listed FUK's cache by hand)."""
    from cuss import config

    from dammit.core.match.service import MatchService

    proj = tmp_path / "proj" / "cache"
    config.set("apps.fuk.cache_dir", str(tmp_path / "fukcache"))
    config.set("apps.fuk.project_cache_dirs", [str(proj)])
    try:
        svc = MatchService.__new__(MatchService)
        svc.cfg = {"match": {"source_roots": [str(tmp_path / "extra"), str(proj)]}}
        assert svc.source_roots() == [str(tmp_path / "fukcache"), str(proj), str(tmp_path / "extra")]
    finally:
        config.set("apps.fuk.cache_dir", None)
        config.set("apps.fuk.project_cache_dirs", None)
