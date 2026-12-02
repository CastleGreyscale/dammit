"""M2 generate path without a GPU: registry, backend wiring, runner logic, store, API.

The LTX runner is driven against a fake pipeline with the same calling
convention as DiffSynth's (``pipe(**kw) -> (video, audio)``, ``pipe.step`` per
denoising step, ``pipe.units``, ``pipe.scheduler``). That checks the
kwargs we build, the variation unit and cancellation, not the model itself.
The real model was checked by hand (see ltx2_audio.py's header).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from dammit.core.engines import inputs as inputs_mod
from dammit.core.engines.diffsynth_backend import DiffSynthBackend
from dammit.core.engines.generations import GenerationStore
from dammit.core.engines.ltx2_audio import (
    PAD_S,
    LTX2AudioRunner,
    align_output,
    clean_regions,
    denoise_for_sigma,
    frames_for,
    region_gain,
    splice,
)
from dammit.core.engines.registry import missing_components, public_models
from dammit.core.engines.service import GenerateService
from dammit.core.task import JobCancelled, TaskContext

ENTRY = {
    "label": "LTX-2.5 Audio",
    "model_id": "Lightricks/LTX-2.5",
    "pipeline": "ltx2",
    "runner": "ltx2_audio",
    "modes": ["t2a", "retake", "variation"],
    "sample_rate": 48000,
    "max_seconds": 20,
    "components": [
        {"pattern": "text_encoders/te.safetensors"},
        {"model_id": "Repack/X", "pattern": "post.safetensors"},
        {"pattern": "diffusion_models/dit.safetensors"},
        {"pattern": "vae/audio.safetensors"},
    ],
    "tokenizer": {"model_id": "Repack/X", "pattern": "tokenizer/"},
    "defaults": {"steps": 4, "cfg_scale": 3.0, "duration": 2.0, "strength": 0.5,
                 "negative_prompt": "bad audio"},
}


# ----------------------------------------------------------------------------- helpers
def test_frames_for_lattice():
    assert frames_for(0) == 9                     # minimum
    assert frames_for(5.0) == 121                 # 120 frames -> 8n+1 = 121
    assert frames_for(5.01) == 121                # 121 frames already cover 5.04 s
    assert frames_for(5.05) == 129
    for s in (0.4, 1, 2.3, 7.7, 20):
        n = frames_for(s)
        assert (n - 1) % 8 == 0 and n / 24 >= min(s, n / 24)


def test_clean_regions():
    assert clean_regions([[3, 1], [0.5, 2], [5, 9], [-1, 0.2], ["x", 1]], 6.0) == [
        (0.0, 0.2), (0.5, 3.0), (5.0, 6.0)]
    assert clean_regions(None, 5) == []
    assert clean_regions([[2, 2]], 5) == []


def test_registry_missing_components(tmp_path):
    root = tmp_path / "models"
    for rel in ("Lightricks/LTX-2.5/text_encoders/te.safetensors",
                "Repack/X/post.safetensors", "Lightricks/LTX-2.5/vae/audio.safetensors"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"x")
    (root / "Repack/X/tokenizer").mkdir(parents=True)
    assert missing_components(ENTRY, str(root)) == ["Lightricks/LTX-2.5/diffusion_models/dit.safetensors"]
    (root / "Lightricks/LTX-2.5/diffusion_models").mkdir()
    (root / "Lightricks/LTX-2.5/diffusion_models/dit.safetensors").write_bytes(b"x")
    pub = public_models({"m": ENTRY}, str(root))[0]
    assert pub["installed"] and pub["modes"] == ["t2a", "retake", "variation"]
    assert missing_components(ENTRY, "") == []    # unknown root: can't tell, don't block


# ----------------------------------------------------------------------------- backend
@dataclass
class FakeModelConfig:
    model_id: str
    origin_file_pattern: str
    offload_dtype: object = None
    offload_device: object = None
    onload_dtype: object = None
    onload_device: object = None
    preparing_dtype: object = None
    preparing_device: object = None
    computation_dtype: object = None
    computation_device: object = None


class FakePipelineCls:
    loads = 0

    @classmethod
    def from_pretrained(cls, torch_dtype=None, device=None, model_configs=(), tokenizer_config=None,
                        vram_limit=None):
        cls.loads += 1
        return SimpleNamespace(configs=model_configs, tokenizer=tokenizer_config, vram_limit=vram_limit)


def _backend(cfg, models=None):
    cfg = {**cfg, "models_root": "/models"}
    b = DiffSynthBackend(cfg, models or {"ltx": ENTRY, "other": {**ENTRY}}, log=lambda *a: None)
    b.pipeline_class = lambda name: (FakePipelineCls, FakeModelConfig)
    b._vram_limit = lambda buffer: 24.0 - buffer
    return b


def test_backend_model_configs_and_presets(cfg):
    import torch

    b = _backend(cfg)
    confs = b.build_model_configs(ENTRY, "low", FakeModelConfig)
    assert [c.model_id for c in confs] == ["Lightricks/LTX-2.5", "Repack/X", "Lightricks/LTX-2.5",
                                           "Lightricks/LTX-2.5"]
    assert all(c.offload_device == "cpu" and c.computation_dtype == torch.bfloat16 for c in confs)
    # fp8 stores only the denoiser in fp8; text encoder and VAE stay bf16
    fp8 = {c.origin_file_pattern: c.offload_dtype for c in b.build_model_configs(ENTRY, "fp8", FakeModelConfig)}
    assert fp8["diffusion_models/dit.safetensors"] == torch.float8_e4m3fn
    assert fp8["text_encoders/te.safetensors"] == torch.bfloat16
    assert fp8["vae/audio.safetensors"] == torch.bfloat16
    # "none" = no offload fields at all
    assert all(c.offload_device is None for c in b.build_model_configs(ENTRY, "none", FakeModelConfig))
    assert b.resolve_preset("nonsense") == "low"


def test_backend_cache_and_lru(cfg):
    FakePipelineCls.loads = 0
    b = _backend(cfg)
    p1 = b.get_pipeline("ltx")
    assert b.get_pipeline("ltx") is p1 and FakePipelineCls.loads == 1
    assert p1.vram_limit == 18.0 and p1.tokenizer.origin_file_pattern == "tokenizer/"
    b.get_pipeline("ltx", "fp8")                     # same model, other preset: replaced
    assert b.loaded() == ["ltx:fp8"]
    b.get_pipeline("other")                          # 1 slot (default): LRU evicted
    assert b.loaded() == ["other:low"]
    assert b.unload_all() == ["other:low"] and b.loaded() == []


# ----------------------------------------------------------------------------- runner
class FakeScheduler:
    def __init__(self):
        self.timesteps = []
        self.sigmas = []

    def set(self, steps, strength):
        import torch
        self.sigmas = torch.linspace(strength, 0, steps + 1)[:-1]
        self.timesteps = self.sigmas * 1000

    def add_noise(self, x0, noise, t):
        return x0 * 0 + 7.0          # marker: proves the variation unit ran


class InputAudioEmbedderStub:
    pass


InputAudioEmbedderStub.__name__ = "LTX2AudioVideoUnit_InputAudioEmbedder"


class FakePipe:
    def __init__(self):
        self.units = [object(), InputAudioEmbedderStub()]
        self.scheduler = FakeScheduler()
        self.audio_vocoder = SimpleNamespace(output_sampling_rate=48000)
        self.calls = []
        self.vram_management_enabled = False

    def step(self, scheduler, latents, progress_id, noise_pred=None, **kw):
        return latents

    def __call__(self, **kw):
        import torch
        self.calls.append(kw)
        self.scheduler.set(kw["num_inference_steps"], kw.get("denoising_strength", 1.0))
        shared = {"input_latents_audio": torch.zeros(1, 2), "audio_noise": torch.ones(1, 2),
                  "audio_latents": torch.ones(1, 2)}
        for u in self.units:
            if hasattr(u, "process"):
                shared, _, _ = u.process(self, shared, {}, {})
        self.seen_latents = shared["audio_latents"]
        for i in range(kw["num_inference_steps"]):
            self.step(self.scheduler, None, progress_id=i)   # audio
        n = int(kw["num_frames"] / 24 * 48000)
        return None, torch.zeros(2, n)


class FakeBackend:
    def __init__(self):
        self.pipe = FakePipe()

    def loaded(self):
        return []

    def unload_all(self):
        return []

    def get_pipeline(self, key, preset=None):
        return self.pipe

    def resolve_preset(self, p):
        return p or "low"

    def release_pipeline_vram(self, pipe, log=None):
        self.released = True


class Ctx(TaskContext):
    def __init__(self, cancel_at=None):
        self.events = []
        self.cancel_at = cancel_at

    def progress(self, done, total, phase=None):
        self.events.append((done, total))

    def cancelled(self):
        return self.cancel_at is not None and len(self.events) >= self.cancel_at

    def log(self, message, level="info"):
        pass


def _input(seconds=3.0, sr=96000):
    return inputs_mod.InputAudio(samples=np.zeros((2, int(seconds * sr)), np.float32), sample_rate=sr,
                                 source={"kind": "upload", "id": "x"})


@pytest.fixture(autouse=True)
def _linear_schedule(monkeypatch):
    monkeypatch.setattr(LTX2AudioRunner, "sigma_fn", staticmethod(lambda steps, ds: ds))


def test_runner_t2a_kwargs_and_progress():
    be = FakeBackend()
    ctx = Ctx()
    res = LTX2AudioRunner(be).generate("ltx", ENTRY, {"mode": "t2a", "prompt": "door", "duration": 5,
                                                      "seed": 3}, ctx)
    kw = be.pipe.calls[0]
    assert kw["audio_only"] and kw["num_frames"] == 121 and kw["seed"] == 3
    assert kw["num_inference_steps"] == 4 and kw["negative_prompt"] == "bad audio"
    assert "retake_audio" not in kw
    assert ctx.events[-1] == (4, 4)
    assert res.sample_rate == 48000 and res.audio.shape[0] == 2
    assert res.params["duration"] == 5.0 and res.params["regions"] is None
    # the step hook was removed: the class method shows through again
    assert "step" not in be.pipe.__dict__


def test_runner_duration_capped_and_prompt_required():
    be = FakeBackend()
    r = LTX2AudioRunner(be)
    res = r.generate("ltx", ENTRY, {"mode": "t2a", "prompt": "x", "duration": 99}, Ctx())
    assert res.params["duration"] == 20.0
    with pytest.raises(ValueError, match="prompt"):
        r.generate("ltx", ENTRY, {"mode": "t2a", "prompt": "  "}, Ctx())
    with pytest.raises(ValueError, match="input"):
        r.generate("ltx", ENTRY, {"mode": "retake", "prompt": "x", "regions": [[0, 1]]}, Ctx())


def test_runner_retake_and_variation():
    be = FakeBackend()
    r = LTX2AudioRunner(be)
    with pytest.raises(ValueError, match="region"):
        r.generate("ltx", ENTRY, {"mode": "retake", "prompt": "x"}, Ctx(), input_audio=_input())
    res = r.generate("ltx", ENTRY, {"mode": "retake", "prompt": "x", "regions": [[1, 9]]}, Ctx(),
                     input_audio=_input(3.0))
    kw = be.pipe.calls[-1]
    # input padded by PAD_S each side; regions shifted into padded time
    assert kw["retake_audio_regions"] == [(1.0 + PAD_S, 3.0 + PAD_S)]
    assert kw["audio_sample_rate"] == 96000
    assert tuple(kw["retake_audio"].shape) == (2, int((3.0 + 2 * PAD_S) * 96000))
    assert "denoising_strength" not in kw
    assert float(be.pipe.seen_latents[0, 0]) == 1.0            # retake starts from noise
    assert res.params["regions"] == [(1.0, 3.0)] and res.params["keep_original"] is True
    assert res.audio.shape == (2, 3 * 48000)                   # back on the input timeline

    res = r.generate("ltx", ENTRY, {"mode": "variation", "prompt": "x", "strength": 0.3}, Ctx(),
                     input_audio=_input(3.0))
    kw = be.pipe.calls[-1]
    assert kw["denoising_strength"] == pytest.approx(0.3, abs=1e-6)
    assert kw["retake_audio_regions"] == [(0.0, 3.0 + 2 * PAD_S)]   # whole padded clip
    assert float(be.pipe.seen_latents[0, 0]) == 7.0            # noised input, not pure noise
    assert res.params["strength"] == 0.3 and res.params["start_sigma"] == pytest.approx(0.3)
    assert res.params["keep_original"] is False                # nothing to keep: no regions
    assert len(be.pipe.units) == 2                             # unit removed afterwards


def test_denoise_for_sigma_inverts_schedule():
    shifted = lambda steps, ds: 7.77 * ds / (7.77 * ds + 1 - ds)   # LTX-like shift, e^2.05
    for target in (0.1, 0.3, 0.6, 0.9):
        assert shifted(30, denoise_for_sigma(target, 30, shifted)) == pytest.approx(target, abs=1e-6)
    assert denoise_for_sigma(1.0, 30, shifted) == 1.0


def test_align_output_undoes_lead_and_pad():
    sr = 48000
    n = sr                                   # 1 s input
    lead, pad = 1054 / sr, 0.25
    click_at = 12345
    # model output: padded-input timeline, shifted early by lead
    out = np.zeros((2, n + int(2 * pad * sr)), np.float32)
    out[:, click_at + int(pad * sr) - 1054] = 1.0
    aligned = align_output(out, sr, pad, lead, n)
    assert aligned.shape == (2, n) and int(np.argmax(aligned[0])) == click_at


def test_region_gain_and_splice():
    sr = 1000
    g = region_gain([(0.2, 0.5)], sr, 1000, 0.03)
    assert g[:200].max() == 0 and g[500:].max() == 0           # outside: exactly original
    assert g[230:470].min() == 1.0                              # inside past the ramps
    assert 0 < g[210] < 1 and 0 < g[490] < 1                    # ramps sit inside the region
    assert region_gain([(0.0, 0.1)], sr, 1000, 0.03)[0] == 1.0   # no ramp at the file edge
    orig = np.ones((2, 1000), np.float32)
    gen = np.full((2, 1000), 2.0, np.float32)
    mixed = splice(orig, gen, g)
    assert np.all(mixed[:, :200] == 1.0) and np.allclose(mixed[:, 300], 2.0)


def test_runner_cancel_releases_vram():
    be = FakeBackend()
    with pytest.raises(JobCancelled):
        LTX2AudioRunner(be).generate("ltx", ENTRY, {"mode": "t2a", "prompt": "x"}, Ctx(cancel_at=2))
    assert be.released and "step" not in be.pipe.__dict__


# ----------------------------------------------------------------------------- store + inputs
def test_generation_store(tmp_path):
    store = GenerationStore(tmp_path / "gens")
    gid = store.new_id()
    audio = np.stack([np.linspace(-1.5, 1.5, 4800), np.zeros(4800)]).astype(np.float32)
    meta = store.save(gid, audio, 48000, {"model": "ltx", "params": {"prompt": "p"}})
    assert meta["duration"] == 0.1 and meta["channels"] == 2 and meta["peak"] == 1.5
    data, sr = sf.read(store.audio_path(gid), dtype="float32")
    assert sr == 48000 and data.shape == (4800, 2) and data.max() == pytest.approx(1.5)  # not clipped
    assert store.list()[0]["id"] == gid and store.get(gid)["params"]["prompt"] == "p"
    for bad in ("../x", "20260101-000000-zzzzzz", "", "a/b"):
        with pytest.raises(KeyError):
            store.dir_of(bad)
    assert store.delete(gid) and store.list() == []


def test_inputs_upload_crop_and_library(tmp_path, monkeypatch, catalog, cfg, ucs, library):
    monkeypatch.setattr(inputs_mod, "uploads_dir", lambda: tmp_path / "uploads")
    sr = 48000
    clip = np.random.default_rng(0).uniform(-0.1, 0.1, (sr * 30, 2)).astype(np.float32)
    path = tmp_path / "long.wav"
    sf.write(path, clip, sr)
    token = inputs_mod.save_upload(path.read_bytes(), "long.WAV")
    assert token == inputs_mod.save_upload(path.read_bytes(), "again.wav")   # content-addressed
    a = inputs_mod.load_input({"kind": "upload", "id": token, "start": 5}, max_seconds=20)
    assert a.samples.shape == (2, 20 * sr) and a.source["start"] == 5 and a.source["end"] == 25
    assert np.allclose(a.samples[:, 0], clip[5 * sr], atol=1e-4)   # 16-bit file
    with pytest.raises(KeyError):
        inputs_mod.load_input({"kind": "upload", "id": "../../etc/passwd"}, 20)
    with pytest.raises(ValueError):
        inputs_mod.save_upload(b"x", "evil.exe")

    from dammit.core.index.scanner import scan_library
    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    scan_library(catalog, cfg, TaskContext(), ucs)
    fid = catalog.search_fts("oak", None)[0][0]
    b = inputs_mod.load_input({"kind": "library", "id": fid}, 20, catalog=catalog)
    assert b.source["label"].startswith("DOORWood") and b.samples.shape[0] == 1


def test_service_run_saves_generation(tmp_path, cfg):
    cfg["generate"] = {"outputs_dir": str(tmp_path / "gens")}
    be = FakeBackend()
    svc = GenerateService(cfg, models={"ltx": ENTRY}, backend=be,
                          runner_classes={"ltx2_audio": LTX2AudioRunner})
    out = svc.run({"model": "ltx", "mode": "t2a", "prompt": "door slam", "duration": 1}, Ctx())
    g = out["generation"]
    assert g["model"] == "ltx" and g["params"]["prompt"] == "door slam" and g["input"] is None
    assert svc.store.audio_path(g["id"]).exists()
    with pytest.raises(ValueError):
        svc.run({"model": "nope", "prompt": "x"}, Ctx())


# ----------------------------------------------------------------------------- API
def test_generate_api(tmp_path, monkeypatch, library):
    """Routes through the real app with the service's backend swapped for the fake."""
    import importlib
    import sys
    import time

    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    cfg_dir.mkdir()
    (cfg_dir / "defaults.json").write_text(json.dumps({"index_dir": str(tmp_path / "index")}))
    (cfg_dir / "models.json").write_text(json.dumps({"_comment": "t", "ltx": ENTRY}))
    monkeypatch.setenv("DAMMIT_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("DAMMIT_DATA_DIR", str(data_dir))
    for mod in [m for m in sys.modules if m.startswith("dammit.")]:
        del sys.modules[mod]
    server = importlib.import_module("dammit.ui.dammit_web_server")
    ltx = importlib.import_module("dammit.core.engines.ltx2_audio")
    server.generator._backend = FakeBackend()
    server.generator._runner_classes = {"ltx2_audio": ltx.LTX2AudioRunner}
    from fastapi.testclient import TestClient

    def wait(c, jid):
        for _ in range(200):
            rec = c.get(f"/api/status/{jid}").json()
            if rec["status"] in ("complete", "failed", "cancelled"):
                return rec
            time.sleep(0.05)
        raise AssertionError("job did not finish")

    try:
        with TestClient(server.app) as c:
            m = c.get("/api/generate/models").json()
            assert m["models"][0]["key"] == "ltx" and "low" in m["vram_presets"]

            jid = c.post("/api/generate", json={"model": "ltx", "prompt": "door", "duration": 1,
                                                "batch": 2, "seed": 5}).json()["job_id"]
            rec = wait(c, jid)
            assert rec["status"] == "complete", rec["error"]
            gens = rec["outputs"]["generations"]
            assert [g["params"]["seed"] for g in gens] == [5, 6]      # batch steps the seed

            hist = c.get("/api/generate/history").json()["generations"]
            assert len(hist) == 2
            gid = hist[0]["id"]
            r = c.get(f"/api/generate/audio/{gid}")
            assert r.status_code == 200 and r.content[:4] == b"RIFF"
            assert len(c.get(f"/api/generate/peaks/{gid}?buckets=50").json()["peaks"]) == 50
            assert c.get("/api/generate/audio/..%2F..%2Fsecret").status_code == 404

            wav = tmp_path / "in.wav"
            sf.write(wav, np.zeros((48000 * 2, 2), np.float32), 48000)
            up = c.post("/api/generate/upload", files={"file": ("in.wav", wav.read_bytes())}).json()
            assert up["kind"] == "upload" and up["duration"] == pytest.approx(2.0)
            assert c.get(f"/api/generate/upload/{up['id']}/audio").status_code == 200

            jid = c.post("/api/generate", json={
                "model": "ltx", "mode": "variation", "prompt": "door", "strength": 0.4,
                "input": {"kind": "upload", "id": up["id"]}}).json()["job_id"]
            rec = wait(c, jid)
            assert rec["status"] == "complete", rec["error"]
            g = rec["outputs"]["generation"]
            assert g["input"]["kind"] == "upload" and g["params"]["strength"] == 0.4

            jid = c.post("/api/generate", json={"model": "ltx", "mode": "variation", "prompt": "x",
                                                "input": {"kind": "generation", "id": g["id"]}}).json()["job_id"]
            assert wait(c, jid)["status"] == "complete"

            assert c.delete(f"/api/generate/item/{gid}").json()["deleted"]
            assert c.post("/api/generate", json={"model": "nope", "prompt": "x"}).status_code == 404
    finally:
        server.library.catalog.close()
        for mod in [m for m in sys.modules if m.startswith("dammit.")]:
            del sys.modules[mod]


# ----------------------------------------------------------------------------- ACE-Step
ACE = {
    "label": "ACE", "model_id": "ACE-Step/acestep-v15-base", "pipeline": "ace_step", "runner": "ace_step",
    "modes": ["t2m", "cover", "repaint"], "max_seconds": 240, "vram_preset": "none",
    "components": [{"pattern": "model.safetensors"}],
    "defaults": {"steps": 6, "cfg_scale": 4.0, "lyrics": "[Instrumental]", "cover_strength": 0.5, "strength": 0.9},
}


class FakeAcePipe:
    """Mimics AceStepPipeline: returns audio normalised to -1 dBFS like the real one."""

    def __init__(self):
        self.vae = SimpleNamespace(sampling_rate=48000)
        self.calls = []
        self.vram_management_enabled = False

    def step(self, scheduler, progress_id=0, **kw):
        return None

    def __call__(self, **kw):
        import torch
        self.calls.append(kw)
        for i in range(kw["num_inference_steps"]):
            self.step(None, progress_id=i)
        n = int(kw["duration"] * 48000)
        if kw.get("src_audio") is not None:
            out = kw["src_audio"].clone()[:, :n]
            for s, e in kw.get("repainting_ranges") or []:
                out[:, int(s * 48000):int(e * 48000)] = 0.9       # loud repainted span
        else:
            out = torch.full((2, n), 0.5)
        return out * (0.891 / out.abs().max())


class FakeAceBackend(FakeBackend):
    def __init__(self):
        self.pipe = FakeAcePipe()
        self.presets_seen = []

    def get_pipeline(self, key, preset=None):
        self.presets_seen.append(preset)
        return self.pipe


def test_fit_gain():
    from dammit.core.engines.ace_step import fit_gain
    rng = np.random.default_rng(1)
    orig = rng.normal(0, 0.1, (2, 48000)).astype(np.float32)
    keep = np.ones(48000, np.float32)
    assert fit_gain(orig * 0.36, orig, keep) == pytest.approx(1 / 0.36, rel=1e-4)
    assert fit_gain(orig * 0.0, orig, keep) == pytest.approx(1.0)        # degenerate -> rms fallback guard


def test_ace_runner_modes():
    from dammit.core.engines.ace_step import AceStepRunner
    be = FakeAceBackend()
    r = AceStepRunner(be)
    res = r.generate("ace", ACE, {"mode": "t2m", "prompt": "dark strings", "duration": 2, "bpm": 90}, Ctx())
    kw = be.pipe.calls[-1]
    assert kw["task_type"] == "text2music" and kw["duration"] == 5            # min 5 s
    assert kw["lyrics"] == "[Instrumental]" and kw["bpm"] == 90 and kw["num_inference_steps"] == 6
    assert be.presets_seen[-1] == "none"                                      # entry default preset
    assert res.sample_rate == 48000

    rng = np.random.default_rng(2)
    src = inputs_mod.InputAudio(samples=rng.normal(0, 0.05, (1, 96000 * 6)).astype(np.float32),
                                sample_rate=96000, source={"kind": "upload", "id": "x"})
    res = r.generate("ace", ACE, {"mode": "repaint", "prompt": "x", "regions": [[2, 3]]}, Ctx(), input_audio=src)
    kw = be.pipe.calls[-1]
    assert kw["task_type"] == "repaint" and kw["repainting_ranges"] == [(2.0, 3.0)]
    assert tuple(kw["src_audio"].shape) == (2, 6 * 48000)                     # resampled, stereo
    # outside the region the original level is restored (fake pipe scaled everything down)
    orig48 = kw["src_audio"].numpy()
    assert np.allclose(res.audio[:, :int(1.9 * 48000)], orig48[:, :int(1.9 * 48000)], atol=1e-5)
    assert res.params["fitted_gain_db"] > 0

    r.generate("ace", ACE, {"mode": "cover", "prompt": "x", "cover_strength": 0.3}, Ctx(), input_audio=src)
    kw = be.pipe.calls[-1]
    assert kw["task_type"] == "cover" and kw["audio_cover_strength"] == 0.3 and kw["denoising_strength"] == 0.9
    with pytest.raises(ValueError):
        r.generate("ace", ACE, {"mode": "repaint", "prompt": "x"}, Ctx(), input_audio=src)
