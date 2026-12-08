"""Match service: analyse a scratch track, edit decisions, render.

Long steps (analyse, render) run as GPU jobs through the server. Edits
(decide, re-match, add or remove an event) are quick and synchronous: one
CLAP forward pass at most.

Generate mode reuses the Generate tab's machinery: the same GenerateService,
so the same cached LTX pipeline, and the same runner. Each generate event is a
``variation`` of the *swapped* effects stem, cropped around the event, with
the event span as its region and keep_original on. The model sees the BOOM
sound in context and returns a related take. Everything outside the event is
spliced back sample-exact, and the LTX runner's alignment keeps the take on
the event's timeline.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np

from dammit.core.engines.inputs import InputAudio, resolve_path
from dammit.core.match.describe import DescribeError, Describer, video_for
from dammit.core.match.events import detect_events
from dammit.core.match.matcher import EventMatcher
from dammit.core.match.media import SR, default_source_roots, list_sources, load_media
from dammit.core.match.render import mute_curve, render_bed, render_swaps
from dammit.core.match.separate import Separator
from dammit.core.match.session import SessionStore, resolve_matches_dir
from dammit.core.task import TaskContext

DETECT_KEYS = ("margin_db", "min_dur", "min_gap", "onset_db")
DECISION_KEYS = ("mode", "file_id", "match_t", "gain_db", "blend", "prompt", "strength", "align")


class MatchService:
    def __init__(self, cfg: dict[str, Any], library, generator, log=print):
        self.cfg = cfg
        self.library = library            # LibraryState: catalog, store, embedders, searcher
        self.generator = generator        # GenerateService
        self.log = log
        self.store = SessionStore(resolve_matches_dir(cfg))
        self.separator = Separator(cfg.get("models_root") or "")
        self.matcher = EventMatcher(library.catalog, library.store, library.embedders, cfg)
        self.describer = Describer(cfg)
        self._sources: dict[str, str] = {}

    @property
    def mcfg(self) -> dict[str, Any]:
        return self.cfg.get("match", {})

    # ------------------------------------------------------------------ sources
    def source_roots(self) -> list[str]:
        """FUK's render folders (always), then any extra match.source_roots.

        FUK's are always included so a FUK render is never missing just
        because a config lists other folders (older configs listed FUK's
        project-less cache by hand)."""
        roots: list[str] = []
        for r in default_source_roots() + list(self.mcfg.get("source_roots") or []):
            key = str(Path(r).expanduser())
            if key not in roots:
                roots.append(key)
        return roots

    def list_sources(self) -> list[dict[str, Any]]:
        items = list_sources(self.source_roots())
        self._sources = {s["id"]: s["path"] for s in items}
        return [{k: v for k, v in s.items() if k != "path"} for s in items]

    def find_source(self, path: str) -> dict[str, Any] | None:
        """The listed source for a FUK render ("Send to DAMMIT"), or None.

        Only ever looks among the sources DAMMIT already lists from its
        roots, never at the path itself, so a client path can't make DAMMIT
        read anything else. FUK may send the clip's video or its
        generated.wav sidecar: both mean the folder's source."""
        want = Path(path).expanduser()
        listed = self.list_sources()
        for s in listed:
            p = Path(self._sources[s["id"]])
            if p == want or p.parent == want.parent:
                return s
        return None

    def _source_path(self, source: dict[str, Any]):
        kind = source.get("kind")
        if kind == "av":
            if source.get("id") not in self._sources:
                self.list_sources()
            p = self._sources.get(source.get("id"))
            if p is None:
                raise KeyError(f"AV source {source.get('id')}")
            return Path(p), source.get("name") or Path(p).name
        if kind == "generation":
            p, label = resolve_path(source, self.library.catalog, self.generator.store)
            return p, label
        if kind == "upload":
            # Uploads may be video here; resolve_path checks the token format.
            p, label = resolve_path(source)
            return p, label
        return resolve_path(source, self.library.catalog, self.generator.store)

    # ------------------------------------------------------------------ analyse
    def analyze(self, source: dict[str, Any], opts: dict[str, Any], ctx: TaskContext) -> dict[str, Any]:
        path, label = self._source_path(source)
        max_s = float(self.mcfg.get("max_seconds", 300))
        ctx.set_phase("loading source")
        audio = load_media(path, SR, max_s, allow_silent=True)
        if audio.shape[1] == 0:
            raise ValueError("The source has no audio")
        if audio.shape[0] > 2:
            audio = audio[:2]
        # A picture with no sound: nothing to separate, detect or match by ear.
        # The session is the bed alone, spotted from the picture.
        silent = not bool(np.any(audio))
        sid = self.store.new_id()
        ctx.log(f"Session {sid}: {label} ({audio.shape[1] / SR:.2f}s, {audio.shape[0]}ch"
                + (", silent" if silent else "") + ")")
        self.store.write_audio(sid, "source", audio, SR)

        separated = False
        if silent:
            stereo = audio if audio.shape[0] == 2 else np.repeat(audio, 2, axis=0)
            stems = {"dialogue": np.zeros_like(stereo), "effects": stereo}
        elif opts.get("separate", True) and self.separator.available:
            ctx.set_phase("separating dialogue / effects")
            t0 = time.perf_counter()
            stems = self.separator.separate(audio, SR)
            ctx.log(f"Separated in {time.perf_counter() - t0:.1f}s")
            separated = True
        else:
            if opts.get("separate", True):
                ctx.log("Demucs weights not found — matching the full mix", "warning")
            stereo = audio if audio.shape[0] == 2 else np.repeat(audio, 2, axis=0)
            stems = {"dialogue": np.zeros_like(stereo), "effects": stereo}
        self.store.write_audio(sid, "dialogue", stems["dialogue"], SR)
        self.store.write_audio(sid, "effects", stems["effects"], SR)
        ctx.check_cancel()

        detect = {k: float(opts[k]) for k in DETECT_KEYS if opts.get(k) is not None}
        events = [] if silent else [e.to_dict() for e in detect_events(stems["effects"], SR, **detect)]
        if not silent:
            ctx.log(f"Detected {len(events)} event(s)")
        for i, ev in enumerate(events):
            ev["id"] = i
            ev["decision"] = {"mode": "keep"}
        mono = stems["effects"].mean(axis=0)
        k = int(opts.get("k") or self.mcfg.get("candidates", 8))
        # No embeddings means nothing for CLAP to match against, so don't load
        # it. Events still get found; the bed still gets prompt matches.
        audio_ok = self.library.searcher.semantic_ready()
        if audio_ok:
            self.matcher.match_events(mono, events, k=k, filters=opts.get("filters"), ctx=ctx)
        elif not silent:
            ctx.log("Library has no embeddings yet — run Embed for audio matching", "warning")
            for ev in events:
                ev["ucs"], ev["candidates"] = [], []
        # The bed: the whole clip as one pseudo-event. Audio windows spread over
        # the clip (not for a silent source: that would match silence), merged
        # with a text search on the generation prompt when there is one, and on
        # the queries spotted from the picture.
        prompt = opts.get("prompt") or self._prompt_of(source, path)
        description = None
        want = opts.get("describe")
        if want is None:
            want = self.describer.auto and (silent or not prompt)
        if want:
            description = self._describe(path, ctx)
        bed_audio, bed_ucs = [], []
        if audio_ok and not silent:
            q = self.matcher.embed_event(mono, 0.0, audio.shape[1] / SR)
            bed_audio = self.matcher.candidates(q, k=k, filters=opts.get("filters"))
            bed_ucs = self.matcher.ucs_guess(q)
        for c in bed_audio:
            c["via"] = "audio"
        bed_text = []
        if prompt:
            bed_text = self.matcher.text_candidates(prompt, k, opts.get("filters"), self.library.searcher)
            for c in bed_text:
                c["via"] = "prompt"
        bed_seen = self._bed_spotted(description, k, opts.get("filters"))
        bed = {"id": -1, "kind": "bed", "start": 0.0, "end": round(audio.shape[1] / SR, 4),
               "ucs": bed_ucs, "candidates": _interleave(_interleave(bed_seen, bed_text, k * 2),
                                                         bed_audio, k * 2),
               "decision": {"mode": "keep"}, "query": prompt}

        auto = opts.get("auto_swap")
        if auto is not None:
            for ev in events:
                top = ev["candidates"][0] if ev["candidates"] else None
                if top and top["score"] >= float(auto):
                    ev["decision"] = {"mode": "swap", "file_id": top["file_id"], "match_t": top["match_t"]}
        session = {
            "id": sid, "created_at": time.time(),
            "source": {**{k: v for k, v in source.items() if k in ("kind", "id", "name")}, "name": label},
            "duration": round(audio.shape[1] / SR, 4), "sample_rate": SR, "separated": separated,
            "silent": silent, "description": description,
            "detect": detect, "events": events, "bed": bed, "prompt": prompt,
            "renders": [], "next_event_id": len(events),
        }
        self.store.save(session)
        return session

    # ------------------------------------------------------------------ describe
    def _describe(self, path, ctx: TaskContext) -> dict[str, Any] | None:
        """Spot the bed from the picture. None (logged, never fatal) when there's
        no video to look at or Ollama can't answer: analysis goes on without it."""
        video = video_for(path)
        if video is None:
            return None
        ctx.set_phase(f"describing the shot ({self.describer.model})")
        t0 = time.perf_counter()
        try:
            d = self.describer.describe(video)
        except DescribeError as e:
            ctx.log(f"Shot description skipped: {e}", "warning")
            return None
        ctx.log(f"Described in {time.perf_counter() - t0:.1f}s: {d['scene']!r} → bed "
                + "; ".join(d["bed"]))
        return d

    def _bed_spotted(self, description: dict[str, Any] | None, k: int,
                     filters: dict[str, Any] | None) -> list[dict[str, Any]]:
        """Bed candidates from each spotted query, round-robin, most important first."""
        if not description or not description.get("bed"):
            return []
        per = [self.matcher.text_candidates(q, k, filters, self.library.searcher)
               for q in description["bed"]]
        out, seen = [], set()
        for i in range(k):
            for qi, lst in enumerate(per):
                if i < len(lst) and lst[i]["file_id"] not in seen:
                    seen.add(lst[i]["file_id"])
                    out.append({**lst[i], "via": "spotted", "spotted": description["bed"][qi]})
        return out[:k * 2]

    def describe(self, sid: str, ctx: TaskContext) -> dict[str, Any]:
        """(Re-)describe a session's shot and refresh the bed's candidates.

        The bed's decision is left alone: a chosen file stays chosen even if it
        drops out of the new list (render reads the file by id).
        """
        s = self.store.get(sid)
        path, _ = self._source_path(s["source"])
        video = video_for(path)
        if video is None:
            raise ValueError("This session's source has no picture to describe")
        ctx.set_phase(f"describing the shot ({self.describer.model})")
        t0 = time.perf_counter()
        try:
            d = self.describer.describe(video)
        except DescribeError as e:
            raise ValueError(str(e)) from e
        ctx.log(f"Described in {time.perf_counter() - t0:.1f}s: {d['scene']!r} → bed "
                + "; ".join(d["bed"]), "success")
        k = int(self.mcfg.get("candidates", 8))
        with self.store.lock(sid):
            s = self.store.get(sid)
            s["description"] = d
            bed = s["bed"]
            seen = self._bed_spotted(d, k, bed.get("filters"))
            rest = [c for c in bed.get("candidates", []) if c.get("via") != "spotted"]
            bed["candidates"] = _interleave(seen, rest, k * 2)
            self.store.save(s)
        return {"session": sid, "description": d}

    # ------------------------------------------------------------------ edits
    def _prompt_of(self, source: dict[str, Any], path) -> str | None:
        from dammit.core.match.media import read_prompt
        if source.get("kind") == "generation":
            try:
                return (self.generator.store.get(str(source["id"])).get("params") or {}).get("prompt")
            except KeyError:
                return None
        return read_prompt(path) if source.get("kind") == "av" else None

    def _event(self, session: dict[str, Any], event_id: int) -> dict[str, Any]:
        if event_id == -1 and session.get("bed"):
            return session["bed"]
        for ev in session["events"]:
            if ev["id"] == event_id:
                return ev
        raise KeyError(f"event {event_id}")

    def decide(self, sid: str, event_id: int, decision: dict[str, Any]) -> dict[str, Any]:
        with self.store.lock(sid):
            s = self.store.get(sid)
            ev = self._event(s, event_id)
            d = {k: v for k, v in decision.items() if k in DECISION_KEYS and v is not None}
            if d.get("mode") not in ("keep", "swap", "generate", "mute"):
                raise ValueError("mode must be keep, swap, generate or mute")
            if event_id == -1 and d["mode"] in ("generate", "mute"):
                raise ValueError("the bed can be kept or swapped")
            if d["mode"] in ("swap", "generate") and d.get("file_id") is None:
                raise ValueError(f"{d['mode']} needs a candidate (file_id)")
            ev["decision"] = d
            return self.store.save(s)

    def _mono_effects(self, sid: str) -> np.ndarray:
        fx, _ = self.store.read_audio(sid, "effects")
        return fx.mean(axis=0)

    def rematch(self, sid: str, event_id: int, text: str | None = None,
                filters: dict[str, Any] | None = None, k: int | None = None) -> dict[str, Any]:
        k = int(k or self.mcfg.get("candidates", 8))
        with self.store.lock(sid):
            s = self.store.get(sid)
            ev = self._event(s, event_id)
            if text:
                q = None
                if ev.get("kind") != "bed":
                    q = self.matcher.embed_event(self._mono_effects(sid), ev["start"], ev["end"])
                ev["candidates"] = self.matcher.text_candidates(text, k, filters, self.library.searcher, q=q)
                for c in ev["candidates"]:
                    c["via"] = "text"
                ev["query"] = text
            else:
                q = self.matcher.embed_event(self._mono_effects(sid), ev["start"], ev["end"])
                ev["candidates"] = self.matcher.candidates(q, k=k, filters=filters)
                for c in ev["candidates"]:
                    c["via"] = "audio"
                ev["ucs"] = self.matcher.ucs_guess(q)
                ev.pop("query", None)
            ev["filters"] = filters or None
            return self.store.save(s)

    def add_event(self, sid: str, start: float, end: float) -> dict[str, Any]:
        with self.store.lock(sid):
            s = self.store.get(sid)
            start, end = max(0.0, min(start, end)), min(s["duration"], max(start, end))
            if end - start < 0.03:
                raise ValueError("Event too short")
            q = self.matcher.embed_event(self._mono_effects(sid), start, end)
            ev = {"id": s.get("next_event_id", len(s["events"])), "start": round(start, 4),
                  "end": round(end, 4), "peak_t": round(start, 4), "peak_db": None, "rms_db": None,
                  "manual": True, "decision": {"mode": "keep"},
                  "ucs": self.matcher.ucs_guess(q),
                  "candidates": self.matcher.candidates(q, k=int(self.mcfg.get("candidates", 8)))}
            s["next_event_id"] = ev["id"] + 1
            s["events"].append(ev)
            s["events"].sort(key=lambda e: e["start"])
            return self.store.save(s)

    def update_event_span(self, sid: str, event_id: int, start: float, end: float) -> dict[str, Any]:
        with self.store.lock(sid):
            s = self.store.get(sid)
            ev = self._event(s, event_id)
            ev["start"], ev["end"] = round(max(0.0, start), 4), round(min(s["duration"], end), 4)
            s["events"].sort(key=lambda e: e["start"])
            return self.store.save(s)

    def delete_event(self, sid: str, event_id: int) -> dict[str, Any]:
        with self.store.lock(sid):
            s = self.store.get(sid)
            s["events"] = [e for e in s["events"] if e["id"] != event_id]
            return self.store.save(s)

    # ------------------------------------------------------------------ render
    def _load_candidate(self, file_id: int, start: float, dur: float) -> np.ndarray:
        import soundfile as sf
        import torch
        import torchaudio

        found = self.library.catalog.file_path(file_id)
        if found is None:
            raise KeyError(f"library file {file_id}")
        path, _ = found
        with sf.SoundFile(str(path)) as f:
            sr = f.samplerate
            s0 = max(0, int(start * sr))
            f.seek(min(s0, f.frames))
            data = f.read(int(dur * sr), dtype="float32", always_2d=True).T
        if sr != SR and data.shape[1]:
            data = torchaudio.functional.resample(torch.from_numpy(np.ascontiguousarray(data)), sr, SR).numpy()
        if start < 0:                         # asked for time before the file: pad
            data = np.concatenate([np.zeros((data.shape[0], int(-start * SR)), np.float32), data], axis=1)
        return data

    def render(self, sid: str, ctx: TaskContext, tail_s: float | None = None) -> dict[str, Any]:
        s = self.store.get(sid)
        dialogue, _ = self.store.read_audio(sid, "dialogue")
        effects, _ = self.store.read_audio(sid, "effects")
        events = s["events"]
        tail = float(tail_s if tail_s is not None else self.mcfg.get("tail_s", 1.5))

        ctx.set_phase("placing library sounds")
        bed = s.get("bed") or {}
        bed_info = None
        if (bed.get("decision") or {}).get("mode") == "swap":
            layer, mask, bed_info = render_bed(effects, SR, bed, events, self._load_candidate,
                                               silent_lufs=float(self.mcfg.get("silent_bed_lufs", -30.0)))
            base = effects * mask[None, :]
            ctx.log(f"Bed: library file {bed_info.get('file_id')} at {bed_info.get('gain_db')} dB "
                    f"({bed_info.get('blend')}, levelled to {bed_info.get('level')})")
        else:
            layer, base = None, effects
        parts: dict[str, np.ndarray] = {}
        fx, placements = render_swaps(base, SR, events, self._load_candidate, tail_s=tail,
                                      level_ref=effects, parts=parts)
        # The stem's layers, kept apart for the AAF export (core/mix/interchange.py):
        # orig + bed + library sounds + generated takes = fx, sample for sample.
        layers = [parts["ducked"]] + ([layer] if layer is not None else [])
        if layer is not None:
            fx = fx + layer
        mutes = []
        for ev in events:                                   # mute: drop the event outright
            if (ev.get("decision") or {}).get("mode") == "mute":
                a, b = int(ev["start"] * SR), min(fx.shape[1], int(ev["end"] * SR))
                if b > a:
                    g = mute_curve(b - a, SR)[None, :]
                    for x in [fx, *layers]:
                        x[:, a:b] *= g
                    mutes.append([a / SR, b / SR])
        ctx.log(f"Placed {len(placements)} library sound(s)")

        generated = []
        gen_events = [ev for ev in events if (ev.get("decision") or {}).get("mode") == "generate"]
        if gen_events:
            generated = self._generate_events(fx, gen_events, ctx)
        gen = None
        if generated:                                       # a take replaces everything under it
            gen = np.zeros_like(fx)
            for g in generated:
                a, m = int(round(g["start"] * SR)), int(round(g["length"] * SR))
                gen[:, a:a + m] = fx[:, a:a + m]
                for x in layers:
                    x[:, a:a + m] = 0

        mix = dialogue + fx
        with self.store.lock(sid):
            s = self.store.get(sid)
            n = len(s.get("renders", [])) + 1
            self.store.write_audio(sid, f"render-{n}-fx", fx, SR)
            self.store.write_audio(sid, f"render-{n}-mix", mix, SR)
            stems = {"orig": layers[0], "bed": layer, "gen": gen}
            for name, x in stems.items():
                if x is not None:
                    self.store.write_audio(sid, f"render-{n}-{name}", x, SR)
            rec = {"n": n, "created_at": time.time(), "mix": f"render-{n}-mix", "fx": f"render-{n}-fx",
                   "parts": {k: (f"render-{n}-{k}" if x is not None else None) for k, x in stems.items()},
                   "mutes": mutes,
                   "placements": [p.__dict__ for p in placements], "generated": generated,
                   "bed": bed_info,
                   "peak": round(float(np.abs(mix).max()), 4),
                   "decisions": {ev["id"]: ev.get("decision") for ev in events},
                   "bed_decision": bed.get("decision")}
            s.setdefault("renders", []).append(rec)
            self.store.save(s)
        ctx.log(f"Render {n}: peak {rec['peak']}", "success")
        return {"session": sid, "render": rec}

    def _generate_events(self, fx: np.ndarray, events: list[dict[str, Any]], ctx: TaskContext) -> list:
        key = self.mcfg.get("generate_model", "ltx25_audio")
        if key not in self.generator.models:
            raise ValueError(f"Generate mode needs model '{key}' in models.json")
        entry = self.generator.models[key]
        runner = self.generator.runner_for(entry)
        max_s = float(entry.get("max_seconds", 20))
        out = []
        for i, ev in enumerate(events):
            ctx.check_cancel()
            d = ev["decision"]
            cand = next((c for c in ev.get("candidates", []) if c["file_id"] == d.get("file_id")), {})
            prompt = d.get("prompt") or _prompt_for(cand, ev)
            ctx.log(f"Generate event {ev['id']} ({i + 1}/{len(events)}): {prompt[:70]!r}")
            c0 = max(0.0, ev["start"] - 1.0)
            c1 = min(fx.shape[1] / SR, max(ev["end"] + 2.0, c0 + 2.0), c0 + max_s)
            crop = fx[:, int(c0 * SR):int(c1 * SR)]
            inp = InputAudio(samples=crop, sample_rate=SR,
                             source={"kind": "match", "label": f"event {ev['id']}", "start": c0, "end": c1})
            region = [[ev["start"] - c0, min(ev["end"] + 0.5, c1) - c0]]
            res = runner.generate(key, entry, {
                "mode": "variation", "prompt": prompt, "regions": region,
                "strength": float(d.get("strength") or self.mcfg.get("generate_strength", 0.45)),
                "keep_original": True, "seed": d.get("seed"),
            }, ctx, input_audio=inp)
            take = res.audio
            if res.sample_rate != SR:
                import torch
                import torchaudio
                take = torchaudio.functional.resample(torch.from_numpy(take), res.sample_rate, SR).numpy()
            if take.shape[0] != fx.shape[0]:
                take = np.repeat(take.mean(axis=0, keepdims=True), fx.shape[0], axis=0)
            a = int(c0 * SR)
            m = min(take.shape[1], fx.shape[1] - a)
            fx[:, a:a + m] = take[:, :m]
            out.append({"event": ev["id"], "prompt": prompt, "seed": res.params.get("seed"),
                        "strength": res.params.get("strength"), "crop": [round(c0, 3), round(c1, 3)],
                        "start": a / SR, "length": m / SR})
        return out


def _interleave(a: list[dict[str, Any]], b: list[dict[str, Any]], k: int) -> list[dict[str, Any]]:
    """Alternate two candidate lists, dropping repeats of a file."""
    out, seen = [], set()
    for i in range(max(len(a), len(b))):
        for lst in (a, b):
            if i < len(lst) and lst[i]["file_id"] not in seen:
                seen.add(lst[i]["file_id"])
                out.append(lst[i])
    return out[:k]


def _prompt_for(cand: dict[str, Any], ev: dict[str, Any]) -> str:
    """A generate prompt from the chosen library sound: its description's first sentence."""
    desc = (cand.get("description") or "").split(". ")[0].strip()
    if desc:
        return desc.rstrip(".") + "."
    if cand.get("fx_name"):
        return f"{cand['fx_name']}."
    u = (ev.get("ucs") or [{}])[0]
    return f"{u.get('category', '').title()} {u.get('subcategory', '').lower()} sound effect.".strip()

