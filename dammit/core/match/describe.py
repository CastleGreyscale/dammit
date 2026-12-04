"""Spot a shot for its bed with a vision-language model (Qwen-VL via Ollama).

FUK already runs Qwen3-VL through an external Ollama server for its prompt
tools, so DAMMIT talks to the same server rather than loading a VLM itself.
Same VRAM policy as FUK: every call passes ``keep_alive=0``, so the model
leaves the GPU as soon as it answers. Diffusion is the main GPU user here and
the VLM is a short visitor. Callers run this inside a ``gpu=True`` job so it
can't land on top of a generation.

The model returns a one-line ``scene`` and 1–3 short ``bed`` queries. They're
short on purpose. Library search ANDs every word through FTS and then falls
back to OR, and CLAP text embeddings blur on long sentences. Most BOOM files
are a single element ("Crowd Conference Hall People Chatting"), so each query
is searched separately. On the three test clips (opera house, convention hall,
bedroom) qwen3-vl:8b took 10–20 s per clip including the model load, and every
query found a fitting AMB/CRWD file in BOOM ONE's top 5.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
from pathlib import Path
from typing import Any

from dammit.core.match.media import VIDEO_EXTS

DESCRIBE_SYSTEM = (
    "You are a sound designer spotting a shot for its background ambience (the bed). "
    "You are given stills sampled evenly across one continuous shot, earliest first.\n\n"
    "Reply with JSON only: {\"scene\": str, \"bed\": [str, ...]}.\n"
    "- scene: one sentence naming the location, time, scale and anything on screen that "
    "would make a continuous sound (weather, crowds, machines, water, traffic).\n"
    "- bed: 1 to 3 short sound-library search queries, 2 to 5 words each, for the ambience "
    "a sound editor would lay under this shot. Name sounds, not pictures: \"large hall room "
    "tone\", \"distant crowd murmur\", \"light rain on leaves\". Most important first. "
    "Only continuous background sound: no one-off effects, no dialogue, no music.\n"
    "Do not mention the stills, images or camera."
)
MAX_QUERIES = 3
MAX_QUERY_WORDS = 6


class DescribeError(RuntimeError):
    """Ollama unreachable, model missing, or an unusable reply."""


def video_for(path: Path | str) -> Path | None:
    """The video to look at for a source: the file itself, or the video beside a
    FUK ``generated.wav`` sidecar. None for plain audio."""
    p = Path(path)
    if p.suffix.lower() in VIDEO_EXTS:
        return p
    if p.name == "generated.wav":
        vids = sorted(q for q in p.parent.iterdir()
                      if q.suffix.lower() in VIDEO_EXTS and not q.name.startswith("."))
        return vids[0] if vids else None
    return None


def sample_frames(path: Path | str, n: int = 6, max_size: int = 512) -> list[str]:
    """``n`` stills spread evenly across the video, as base64 JPEGs.

    Seeks to each time instead of decoding the whole clip, so a five-minute
    source costs the same as a short one. Samples sit at (i + 0.5) / n of the
    duration, the same as FUK: never on a black first or last frame.
    """
    import av

    out: list[str] = []
    with av.open(str(path)) as c:
        if not c.streams.video:
            raise DescribeError(f"{Path(path).name} has no video track")
        s = c.streams.video[0]
        dur = None
        if s.duration and s.time_base:
            dur = float(s.duration * s.time_base)
        elif c.duration:
            dur = c.duration / 1_000_000
        times = [(i + 0.5) * dur / n for i in range(n)] if dur else [None]
        for t in times:
            img = None
            if t is not None:
                c.seek(int(t / s.time_base), stream=s, backward=True)
            for frame in c.decode(s):
                if t is None or frame.time is None or frame.time >= t - 1e-3:
                    img = frame.to_image()
                    break
            if img is not None:
                out.append(_jpeg(img, max_size))
    if not out:
        raise DescribeError(f"Could not decode any frames from {Path(path).name}")
    return out


def _jpeg(img, max_size: int) -> str:
    img = img.convert("RGB")
    img.thumbnail((max_size, max_size))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82)
    return base64.b64encode(buf.getvalue()).decode()


def parse_reply(text: str) -> dict[str, Any]:
    """{scene, bed[]} from the model's reply. Tolerates <think> blocks, code
    fences and a bare string for ``bed``; trims queries to a searchable length."""
    if "</think>" in text:
        text = text.split("</think>")[-1]
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise DescribeError(f"No JSON in the model's reply: {text[:120]!r}")
    try:
        data = json.loads(m.group(0))
    except ValueError as e:
        raise DescribeError(f"Bad JSON from the model: {text[:120]!r}") from e
    bed = data.get("bed") or []
    if isinstance(bed, str):
        bed = re.split(r"[;,\n]", bed)
    queries: list[str] = []
    for q in bed:
        if not isinstance(q, str):
            continue
        q = " ".join(re.sub(r"[^\w\s'-]", " ", q).split()[:MAX_QUERY_WORDS]).strip().lower()
        if q and q not in queries:
            queries.append(q)
    scene = data.get("scene")
    scene = " ".join(scene.split()) if isinstance(scene, str) else ""
    if not queries and not scene:
        raise DescribeError("The model returned neither a scene nor bed queries")
    return {"scene": scene, "bed": queries[:MAX_QUERIES]}


class Describer:
    def __init__(self, cfg: dict[str, Any]):
        d = cfg.get("describe", {})
        self.host = (os.environ.get("OLLAMA_HOST") or d.get("ollama_host")
                     or "http://localhost:11434").rstrip("/")
        self.model = d.get("model", "qwen3-vl:8b")
        self.frames = int(d.get("frames", 6))
        self.max_size = int(d.get("max_size", 512))
        self.timeout = float(d.get("timeout_s", 120))
        self.max_tokens = int(d.get("max_tokens", 4096))
        self.enabled = bool(d.get("enabled", True))
        self.auto = bool(d.get("auto", True))

    def health(self) -> dict[str, Any]:
        """Is Ollama up, and is the model pulled? Short timeout: the Match tab
        calls this each time it lists sources."""
        if not self.enabled:
            return {"available": False, "model": self.model, "error": "describe.enabled is false"}
        import httpx

        try:
            r = httpx.get(f"{self.host}/api/tags", timeout=1.5)
            r.raise_for_status()
        except httpx.HTTPError as e:
            return {"available": False, "model": self.model, "error": str(e) or type(e).__name__}
        names = {m.get("name", "") for m in r.json().get("models", []) or []}
        present = self.model in names
        return {"available": present, "model": self.model,
                "error": None if present else f"ollama pull {self.model}"}

    def describe(self, video: Path | str) -> dict[str, Any]:
        """Spot ``video``: {scene, bed[], model, frames}."""
        if not self.enabled:
            raise DescribeError("Shot description is disabled (describe.enabled)")
        import httpx

        images = sample_frames(video, self.frames, self.max_size)
        payload = {
            "model": self.model, "stream": False, "keep_alive": 0, "format": "json",
            # Low temperature: this is spotting, not writing. Re-describing the
            # same shot should give the same queries. num_predict is a hard cap
            # on reasoning + answer. qwen3-vl:8b always reasons first, and Ollama
            # ignores think=false for it: about 1,600 tokens of hidden thinking
            # (6.6k chars) before a 40-token answer on the opera clip. On
            # featureless frames (a flat grey test clip) the thinking never
            # ended and held the GPU until the 150 s client timeout. 4096 leaves
            # room for real shots and bounds a runaway to about 35 s.
            # qwen2.5vl:7b doesn't think (5-9 s), but its queries broke the
            # rules: music, visual words, copied prompt examples.
            "options": {"temperature": 0.2, "num_predict": self.max_tokens},
            "messages": [{"role": "system", "content": DESCRIBE_SYSTEM},
                         {"role": "user", "content": "Spot this shot.", "images": images}],
        }
        try:
            r = httpx.post(f"{self.host}/api/chat", json=payload, timeout=self.timeout)
        except httpx.TimeoutException as e:
            raise DescribeError(f"Ollama timed out after {self.timeout:.0f}s") from e
        except httpx.HTTPError as e:
            raise DescribeError(f"Ollama unavailable at {self.host}. Is `ollama serve` running?") from e
        if r.status_code == 404:
            raise DescribeError(f"Model {self.model} not pulled. Run: ollama pull {self.model}")
        if r.status_code >= 400:
            raise DescribeError(f"Ollama error {r.status_code}: {r.text[:200]}")
        body = r.json()
        content = ((body.get("message") or {}).get("content") or "").strip()
        if body.get("done_reason") == "length" and not content:
            raise DescribeError(f"{self.model} produced no description (hit the "
                                f"{self.max_tokens}-token cap: nothing to spot in the picture?)")
        out = parse_reply(content)
        return {**out, "model": self.model, "frames": len(images)}
