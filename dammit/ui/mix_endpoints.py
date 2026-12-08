"""Mix tab routes (M4): loudness analysis, export jobs, export files."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from dammit.core import audio_io
from dammit.core.mix.mixer import TARGETS
from dammit.core.mix.service import MixService
from dammit.ui.jobs import JobConflict, JobManager

_MEDIA = {".wav": "audio/wav", ".mp4": "video/mp4", ".mov": "video/quicktime",
          ".aaf": "application/octet-stream", ".edl": "text/plain; charset=utf-8"}


class ExportRequest(BaseModel):
    render: int | None = None            # None = latest render, 0 = original effects
    target: str | None = "streaming"     # off | streaming | web | ebu_r128 | atsc_a85 | match_source
    settings: dict[str, Any] | None = None
    video: bool = True
    video_codec: str = "aac"
    write_to_source: bool = False
    aaf: bool = False                    # edit.aaf: the render as a session (Pro Tools, Resolve)
    edl: bool = False                    # edit.edl: CMX 3600 cut list of the library sounds


def setup_mix_routes(app: FastAPI, *, service: MixService, jobs: JobManager, log) -> None:

    @app.get("/api/mix/sessions")
    def sessions():
        return {"sessions": service.sessions(),
                "targets": {**{k: v for k, v in TARGETS.items()}, "match_source": "source"}}

    @app.get("/api/mix/sessions/{sid}/analyze")
    def analyze(sid: str, render: int | None = None):
        try:
            return service.analyze(sid, render)
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'")) from None

    @app.get("/api/mix/sessions/{sid}/exports")
    def exports(sid: str):
        try:
            return {"exports": service.exports(sid)}
        except KeyError:
            raise HTTPException(404, "session not found") from None

    @app.post("/api/mix/sessions/{sid}/export")
    async def export(sid: str, req: ExportRequest):
        try:
            service.store.get(sid)
        except KeyError:
            raise HTTPException(404, "session not found") from None
        if req.video_codec not in ("aac", "pcm"):
            raise HTTPException(400, "video_codec must be aac or pcm")
        opts = req.model_dump()

        def run(ctx):
            return service.export(sid, opts, ctx)

        try:
            job_id = jobs.start("mix-export", run, params={"session": sid, **opts},
                                exclusive=f"match:{sid}")
        except JobConflict as e:
            raise HTTPException(409, detail={"message": "this session is busy", "job_id": e.job_id}) from e
        return {"job_id": job_id}

    def _file(sid: str, n: int, name: str):
        try:
            return service.export_file(sid, n, name)
        except KeyError:
            raise HTTPException(404, "file not found") from None

    @app.get("/api/mix/sessions/{sid}/exports/{n}/{name}")
    def export_file(sid: str, n: int, name: str):
        p = _file(sid, n, name)
        return FileResponse(p, media_type=_MEDIA.get(p.suffix, "application/octet-stream"),
                            filename=f"dammit_{sid}_{n}_{name}", content_disposition_type="inline")

    @app.get("/api/mix/sessions/{sid}/exports/{n}/peaks/{name}")
    def export_peaks(sid: str, n: int, name: str, buckets: int = Query(800, ge=50, le=4000)):
        p = _file(sid, n, name)
        if p.suffix != ".wav":
            raise HTTPException(400, "peaks are for audio files")
        return audio_io.compute_peaks(p, buckets)
