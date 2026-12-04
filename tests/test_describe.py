"""Shot description (Qwen-VL via Ollama) and silent sources, with a fake Ollama.

No network: httpx is monkeypatched, and the shared cfg points Ollama at a port
that refuses connections.
"""

from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile as sf

from dammit.core.match import describe as dmod
from dammit.core.match.describe import DescribeError, Describer, parse_reply, video_for
from dammit.core.match.media import list_sources, load_media
from dammit.core.task import TaskContext
from tests.test_match import match_env  # noqa: F401 - shared fixture

SR = 48000


def make_silent_video(path, seconds=2.0, fps=12):
    """A tiny mpeg4 clip with no audio track; brightness ramps so frames differ."""
    import av

    with av.open(str(path), "w") as c:
        v = c.add_stream("mpeg4", rate=fps)
        v.width, v.height, v.pix_fmt = 64, 48, "yuv420p"
        for i in range(int(seconds * fps)):
            img = np.full((48, 64, 3), (i * 9) % 255, np.uint8)
            for p in v.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                c.mux(p)
        for p in v.encode(None):
            c.mux(p)
    return path


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class _LogCtx(TaskContext):
    def __init__(self):
        self.lines = []

    def log(self, message, level="info"):
        self.lines.append((level, message))


# ----------------------------------------------------------------------------- parsing
def test_parse_reply_variants():
    r = parse_reply('<think>hmm</think>```json\n{"scene": "A  hall.", "bed": '
                    '["Large Hall Room Tone!", "large hall room tone", "distant crowd murmur", '
                    '"wind", "extra one"]}\n```')
    assert r["scene"] == "A hall."
    assert r["bed"] == ["large hall room tone", "distant crowd murmur", "wind"]   # deduped, capped at 3
    assert parse_reply('{"scene": "x", "bed": "rain on roof; distant thunder"}')["bed"] == \
        ["rain on roof", "distant thunder"]
    long = parse_reply('{"bed": ["one two three four five six seven eight"]}')["bed"][0]
    assert len(long.split()) == dmod.MAX_QUERY_WORDS
    with pytest.raises(DescribeError):
        parse_reply("no json here")
    with pytest.raises(DescribeError):
        parse_reply('{"scene": "", "bed": []}')


def test_video_for(tmp_path):
    (tmp_path / "a").mkdir()
    vid = make_silent_video(tmp_path / "a" / "clip.mp4")
    assert video_for(vid) == vid
    side = tmp_path / "a" / "generated.wav"
    sf.write(side, np.zeros((SR, 2)), SR)
    assert video_for(side) == vid                 # FUK sidecar → the mp4 beside it
    plain = tmp_path / "b.wav"
    sf.write(plain, np.zeros(SR), SR)
    assert video_for(plain) is None


# ----------------------------------------------------------------------------- media
def test_silent_video_media(tmp_path):
    (tmp_path / "proj" / "shot").mkdir(parents=True)
    vid = make_silent_video(tmp_path / "proj" / "shot" / "silent.mp4")
    with pytest.raises(ValueError):
        load_media(vid)                            # still an error unless asked for
    x = load_media(vid, allow_silent=True)
    assert x.shape[0] == 2 and not x.any()
    assert abs(x.shape[1] / SR - 2.0) < 0.1        # as long as the picture
    assert load_media(vid, max_seconds=1.0, allow_silent=True).shape[1] == SR
    src = list_sources([str(tmp_path)])
    assert len(src) == 1 and src[0]["silent"] and src[0]["kind"] == "silent"

    frames = dmod.sample_frames(vid, n=4, max_size=32)
    assert len(frames) == 4 and len(set(frames)) > 1   # spread across the clip, not one frame


# ----------------------------------------------------------------------------- client
def test_describer_payload_and_errors(tmp_path, monkeypatch, cfg):
    import httpx

    vid = make_silent_video(tmp_path / "s.mp4")
    seen = {}

    def post(url, json=None, timeout=None):
        seen.update(url=url, payload=json)
        return _Resp(200, {"message": {"content": '{"scene": "A bedroom at night.", '
                                                  '"bed": ["bedroom room tone"]}'}})

    monkeypatch.setattr(httpx, "post", post)
    d = Describer(cfg).describe(vid)
    assert d["bed"] == ["bedroom room tone"] and d["frames"] == 6 and d["model"]
    p = seen["payload"]
    assert p["keep_alive"] == 0 and p["format"] == "json"       # leaves VRAM right away
    assert len(p["messages"][1]["images"]) == 6
    assert seen["url"].startswith("http://127.0.0.1:9/")

    # A runaway reply that hit the token cap is a clear error, not "No JSON".
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _Resp(200, {
        "done_reason": "length", "message": {"content": "\n\n  "}}))
    with pytest.raises(DescribeError, match="token cap"):
        Describer(cfg).describe(vid)
    assert p["options"]["num_predict"] == 4096

    monkeypatch.setattr(httpx, "post", lambda *a, **k: _Resp(404, {}))
    with pytest.raises(DescribeError, match="ollama pull"):
        Describer(cfg).describe(vid)

    def refuse(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "post", refuse)
    with pytest.raises(DescribeError, match="unavailable"):
        Describer(cfg).describe(vid)

    h = Describer(cfg).health()                    # real call to the refusing port
    assert h["available"] is False

    monkeypatch.setenv("OLLAMA_HOST", "http://elsewhere:1234/")
    assert Describer(cfg).host == "http://elsewhere:1234"   # env wins, like FUK


# ----------------------------------------------------------------------------- service
@pytest.fixture
def silent_env(match_env, tmp_path):  # noqa: F811
    import importlib

    svc, _ = match_env
    live_inputs = importlib.import_module("dammit.core.engines.inputs")
    vid = make_silent_video(tmp_path / "silent.mp4", seconds=3.0)
    token = live_inputs.save_upload(vid.read_bytes(), "silent.mp4")
    return svc, token


def test_analyze_silent_source_spots_and_levels_bed(silent_env, monkeypatch):
    from dammit.core.mix.loudness import integrated_lufs

    svc, token = silent_env
    calls = []

    def fake(video):
        calls.append(video)
        return {"scene": "Rain on a tin roof.", "bed": ["rain roof", "oak door"],
                "model": "fake-vl", "frames": 6}

    monkeypatch.setattr(svc.describer, "describe", fake)
    s = svc.analyze({"kind": "upload", "id": token, "name": "silent.mp4"}, {"separate": True},
                    TaskContext())
    assert s["silent"] and not s["separated"] and s["events"] == []
    assert len(calls) == 1 and s["description"]["scene"] == "Rain on a tin roof."
    bed = s["bed"]
    spotted = [c for c in bed["candidates"] if c["via"] == "spotted"]
    assert spotted and all(c["via"] != "audio" for c in bed["candidates"])   # never matched silence
    names = [c["filename"] for c in spotted]
    assert names[0].startswith("rain_on_tin_roof") and any("DOORWood" in n for n in names)
    assert {c["spotted"] for c in spotted} == {"rain roof", "oak door"}

    rain = spotted[0]
    s = svc.decide(s["id"], -1, {"mode": "swap", "file_id": rain["file_id"], "match_t": 0.0})
    r = svc.render(s["id"], TaskContext())["render"]
    assert r["bed"]["level"] == "-30 LUFS"
    fx, _ = svc.store.read_audio(s["id"], r["fx"])
    src, _ = svc.store.read_audio(s["id"], "source")
    assert fx.shape[1] == src.shape[1]
    assert abs(integrated_lufs(fx, SR) - (-30.0)) < 1.0      # fades nudge it a little

    # Re-describe: new spotted candidates, the chosen bed is kept.
    monkeypatch.setattr(svc.describer, "describe", lambda v: {
        "scene": "A pistol range.", "bed": ["pistol shot"], "model": "fake-vl", "frames": 6})
    out = svc.describe(s["id"], TaskContext())
    s = svc.store.get(s["id"])
    assert out["description"]["bed"] == ["pistol shot"] and s["description"]["scene"] == "A pistol range."
    assert s["bed"]["candidates"][0]["spotted"] == "pistol shot"
    assert s["bed"]["decision"]["file_id"] == rain["file_id"]


def test_describe_failure_is_not_fatal(silent_env):
    svc, token = silent_env                        # cfg's Ollama refuses connections
    ctx = _LogCtx()
    s = svc.analyze({"kind": "upload", "id": token, "name": "silent.mp4"}, {}, ctx)
    assert s["silent"] and s["description"] is None
    assert any(lvl == "warning" and "description skipped" in m for lvl, m in ctx.lines)
    with pytest.raises(ValueError):
        svc.describe(s["id"], TaskContext())       # on demand, the error is surfaced


def test_audio_upload_is_not_described(match_env, monkeypatch):  # noqa: F811
    svc, token = match_env                         # a wav: nothing to look at
    monkeypatch.setattr(svc.describer, "describe", lambda v: pytest.fail("described a wav"))
    s = svc.analyze({"kind": "upload", "id": token, "name": "scratch.wav"}, {}, TaskContext())
    assert not s["silent"] and s["description"] is None and len(s["events"]) == 2
