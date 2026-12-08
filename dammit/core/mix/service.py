"""Mix service: mix a match session's stems and export WAVs and video.

An export lives inside its session: ``<session>/exports/<n>/`` holds
``mix.wav`` (24-bit), post-fader stems (float, since they're pre-limiter and
may exceed 0 dBFS), ``video.mp4`` or ``video.mov`` when the source had
picture, and ``export.json`` (settings and a loudness report).

The source video comes from the session's source:
- a FUK sidecar → the video beside it (``generated.mp4``);
- a video source → itself;
- audio-only sources → no video export.

``aaf`` / ``edl`` add the render as an editable session for a sound editor:
``edit.aaf`` (Pro Tools, Resolve/Fairlight: every clip on its own track, audio
embedded) and ``edit.edl`` (a CMX 3600 cut list of the library sounds), see
core/mix/interchange.py. They come from the Match render, before this tab's
mix settings.

``write_to_source`` also copies the video and mix next to a FUK generation
(``<stem>_dammit.mp4`` / ``.wav``), so FUK's browser sees the re-sounded clip.
It's opt-in, and never overwrites FUK's own files.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

import numpy as np

from dammit.core.match.media import VIDEO_EXTS
from dammit.core.mix.mixer import TARGETS, MixSettings, mix
from dammit.core.mix.mux import has_video, mux_audio
from dammit.core.task import TaskContext

SR = 48000
EXPORT_FILE_RE = re.compile(r"^(mix|dialogue|effects)\.wav$|^video\.(mp4|mov)$|^edit\.(aaf|edl)$")


class MixService:
    def __init__(self, cfg: dict[str, Any], matcher, log=print):
        self.cfg = cfg
        self.matcher = matcher            # MatchService: its store and source resolution
        self.log = log

    @property
    def store(self):
        return self.matcher.store

    # ------------------------------------------------------------------ sources
    def source_video(self, session: dict[str, Any]) -> Path | None:
        try:
            path, _ = self.matcher._source_path(session.get("source") or {})
        except (KeyError, ValueError):
            return None
        path = Path(path)
        if path.suffix.lower() in VIDEO_EXTS:
            return path if has_video(path) else None
        for ext in (".mp4", ".mov", ".mkv", ".webm"):
            cand = path.with_suffix(ext)
            if cand.exists() and has_video(cand):
                return cand
        return None

    def _interchange(self, session: dict[str, Any], render: int, e: Path, opts: dict[str, Any],
                     ctx: TaskContext) -> dict[str, Any]:
        """edit.aaf / edit.edl for one render. A problem is a warning in the
        log, never a failed export: the mix and video are still good."""
        from dammit.core.mix.interchange import (
            InterchangeError,
            render_tracks,
            write_aaf,
            write_edl,
        )

        sid = session["id"]
        catalog = self.matcher.library.catalog
        title = f"DAMMIT {session.get('source', {}).get('name') or sid} render {render}"

        def found(fid: int):
            return catalog.file_path(int(fid))

        out: dict[str, Any] = {"files": []}
        try:
            if opts.get("aaf"):
                ctx.set_phase("writing AAF")
                tracks = render_tracks(
                    session, render,
                    read_audio=lambda name: self.store.read_audio(sid, name)[0],
                    load_candidate=self.matcher._load_candidate,
                    file_name=lambda fid: str(found(fid)[0]) if found(fid) else f"library {fid}",
                    handle_s=float(opts.get("handle_s", 1.0)))
                out["aaf"] = write_aaf(tracks, e / "edit.aaf", title)
                out["files"].append("edit.aaf")
                ctx.log(f"AAF: {out['aaf']['clips']} clip(s) on {len(tracks)} track(s) → edit.aaf")
            if opts.get("edl"):
                fps = self._fps(session) or 24.0

                def duration(fid: int):
                    f = found(fid)
                    return (f[1]["frames"] / f[1]["sr"]) if f and f[1].get("sr") else None

                out["edl"] = write_edl(session, render, e / "edit.edl", title=title, fps=fps,
                                       file_path=lambda fid: str(found(fid)[0]) if found(fid) else None,
                                       file_duration=duration)
                out["files"].append("edit.edl")
                ctx.log(f"EDL: {out['edl']['events']} event(s) at {out['edl']['fps']} fps → edit.edl")
        except InterchangeError as err:
            ctx.log(str(err), "warning")
        return out

    def _fps(self, session: dict[str, Any]) -> float | None:
        src = self.source_video(session)
        if src is None:
            return None
        try:
            import av

            with av.open(str(src)) as c:
                rate = c.streams.video[0].average_rate
            return float(rate) if rate else None
        except Exception:  # noqa: BLE001 — a frame rate guess, not essential
            return None

    def sessions(self) -> list[dict[str, Any]]:
        out = []
        for s in self.store.list(500):
            try:
                full = self.store.get(s["id"])
            except KeyError:
                continue
            out.append({**s, "has_video": self.source_video(full) is not None,
                        "exports": len(self._exports(s["id"]))})
        return out

    def _exports_dir(self, sid: str) -> Path:
        return self.store.dir_of(sid) / "exports"

    def _exports(self, sid: str) -> list[dict[str, Any]]:
        d = self._exports_dir(sid)
        if not d.exists():
            return []
        out = []
        for e in sorted(d.iterdir(), key=lambda p: int(p.name) if p.name.isdigit() else 0):
            if e.name.isdigit() and (e / "export.json").exists():
                out.append(json.loads((e / "export.json").read_text(encoding="utf-8")))
        return out

    def exports(self, sid: str) -> list[dict[str, Any]]:
        self.store.dir_of(sid)
        return self._exports(sid)

    def export_file(self, sid: str, n: int, name: str) -> Path:
        if not EXPORT_FILE_RE.match(name or ""):
            raise KeyError(name)
        p = self._exports_dir(sid) / str(int(n)) / name
        if not p.exists():
            raise KeyError(name)
        return p

    # ------------------------------------------------------------------ stems
    def load_stems(self, sid: str, render: int | None) -> tuple[dict[str, np.ndarray], np.ndarray]:
        """(stems, source) at 48 kHz. ``render`` None/0 = the original effects stem."""
        s = self.store.get(sid)
        dialogue, _ = self.store.read_audio(sid, "dialogue")
        source, _ = self.store.read_audio(sid, "source")
        if render:
            rec = next((r for r in s.get("renders", []) if r["n"] == int(render)), None)
            if rec is None:
                raise KeyError(f"render {render}")
            effects, _ = self.store.read_audio(sid, rec["fx"])
        else:
            effects, _ = self.store.read_audio(sid, "effects")
        stems = {"effects": effects}
        if s.get("separated"):
            stems["dialogue"] = dialogue
        return stems, source

    def analyze(self, sid: str, render: int | None) -> dict[str, Any]:
        from dammit.core.mix.loudness import integrated_lufs, true_peak_db

        stems, source = self.load_stems(sid, render)
        out = {"source": {"lufs": round(integrated_lufs(source), 2), "true_peak_db": round(true_peak_db(source), 2)}}
        for k, v in stems.items():
            out[k] = {"lufs": round(integrated_lufs(v), 2), "true_peak_db": round(true_peak_db(v), 2)}
        return out

    # ------------------------------------------------------------------ export
    def export(self, sid: str, opts: dict[str, Any], ctx: TaskContext) -> dict[str, Any]:
        import soundfile as sf

        session = self.store.get(sid)
        render = opts.get("render")
        if render is None and session.get("renders"):
            render = session["renders"][-1]["n"]
        settings = dict(opts.get("settings") or {})
        preset = opts.get("target")
        if preset in TARGETS and "target_lufs" not in settings:
            settings["target_lufs"] = TARGETS[preset]
        if preset == "match_source":
            settings["match_source"] = True
        ms = MixSettings.from_dict(settings)

        ctx.set_phase("mixing")
        stems, source = self.load_stems(sid, render)
        out, post, report = mix(stems, ms, SR, source=source)
        ctx.log(f"Mix: {report['pre_lufs']} → {report['lufs']} LUFS, true peak {report['true_peak_db']} dBTP, "
                f"limiter {report['limiter_gr_db']} dB")

        with self.store.lock(sid):
            d = self._exports_dir(sid)
            d.mkdir(parents=True, exist_ok=True)
            n = max([int(p.name) for p in d.iterdir() if p.name.isdigit()] + [0]) + 1
            e = d / str(n)
            e.mkdir()
        sf.write(str(e / "mix.wav"), out.T, SR, subtype="PCM_24")
        files = ["mix.wav"]
        for name, x in post.items():
            sf.write(str(e / f"{name}.wav"), x.T, SR, subtype="FLOAT")
            files.append(f"{name}.wav")

        video = None
        if opts.get("video", True):
            src_video = self.source_video(session)
            if src_video is not None:
                ctx.set_phase("muxing video")
                codec = opts.get("video_codec", "aac")
                vname = "video.mov" if codec == "pcm" else "video.mp4"
                video = mux_audio(src_video, out, SR, e / vname, codec=codec)
                video["source"] = src_video.name
                files.append(vname)
                ctx.log(f"Video: {src_video.name} + new {codec} track → {vname}")
            else:
                ctx.log("No source video for this session: audio-only export")

        interchange = {}
        if (opts.get("aaf") or opts.get("edl")) and render:
            interchange = self._interchange(session, int(render), e, opts, ctx)
            files += interchange.pop("files")
        elif opts.get("aaf") or opts.get("edl"):
            ctx.log("AAF/EDL export needs a Match render (this export is of the original effects)",
                    "warning")

        written = []
        if opts.get("write_to_source") and session.get("source", {}).get("kind") == "av":
            try:
                src_path, _ = self.matcher._source_path(session["source"])
                base = Path(src_path).parent / f"{Path(src_path).stem}_dammit"
                shutil.copyfile(e / "mix.wav", base.with_suffix(".wav"))
                written.append(str(base.with_suffix(".wav")))
                if video:
                    vext = Path(video["path"]).suffix
                    shutil.copyfile(video["path"], base.with_suffix(vext))
                    written.append(str(base.with_suffix(vext)))
                ctx.log(f"Wrote next to the source: {', '.join(Path(w).name for w in written)}")
            except OSError as err:
                ctx.log(f"Could not write next to the source: {err}", "warning")

        meta = {"n": n, "created_at": time.time(), "render": render, "files": files,
                "video": video and {k: v for k, v in video.items() if k != "path"},
                "written_to_source": [Path(w).name for w in written], "report": report,
                "target": preset, "interchange": interchange}
        (e / "export.json").write_text(json.dumps(meta, indent=1, default=str))
        return {"session": sid, "export": meta}
