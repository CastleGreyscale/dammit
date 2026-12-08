"""Match tab routes (M3).

Analyse and render are GPU jobs: demucs and CLAP, and LTX for generate
events. Describe (Qwen-VL on Ollama, same GPU) is one too. Each session
renders or describes in its own exclusive slot, ``match:<id>``.
Decisions, re-matches and event edits are synchronous. Audio is served by
session id + a fixed set of names; sources come from the configured roots by
hashed id, or from uploads by token.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from dammit.core import audio_io
from dammit.core.engines.inputs import save_upload
from dammit.core.match.service import MatchService
from dammit.ui.jobs import JobConflict, JobManager


class SourceRef(BaseModel):
    kind: str                      # av | upload | generation | library
    id: str | int
    name: str | None = None


class AnalyzeRequest(BaseModel):
    source: SourceRef
    separate: bool = True
    margin_db: float | None = None
    min_dur: float | None = None
    min_gap: float | None = None
    onset_db: float | None = None
    k: int | None = None
    prompt: str | None = None
    describe: bool | None = None        # None = describe.auto (silent, or no prompt)
    auto_swap: float | None = None
    filters: dict[str, Any] | None = None


class DecisionRequest(BaseModel):
    mode: str
    file_id: int | None = None
    match_t: float | None = None
    gain_db: float | None = None
    blend: str | None = None
    prompt: str | None = None
    strength: float | None = None
    align: bool | None = None


class RematchRequest(BaseModel):
    text: str | None = None
    filters: dict[str, Any] | None = None
    k: int | None = None


class SpanRequest(BaseModel):
    start: float
    end: float


class RenderRequest(BaseModel):
    tail_s: float | None = None


def setup_match_routes(app: FastAPI, *, service: MatchService, jobs: JobManager, log) -> None:

    def _session(sid: str) -> dict[str, Any]:
        try:
            return service.store.get(sid)
        except KeyError:
            raise HTTPException(404, "session not found") from None

    def _guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'")) from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.get("/api/match/sources")
    def sources():
        return {"sources": service.list_sources(),
                "separator": service.separator.available,
                "describer": service.describer.health(),
                "running": {k: v for k, v in jobs._exclusive.items() if k.startswith("match")}}

    @app.get("/api/match/sources/find")
    def find_source(path: str):
        """FUK's "Send to DAMMIT": which listed source is this render?"""
        found = service.find_source(path)
        if not found:
            raise HTTPException(404, "That clip isn't in DAMMIT's source folders. Open its project "
                                     "in FUK once (FUK then shares the folder), or add the folder "
                                     "to match.source_roots.")
        return found

    @app.post("/api/match/upload")
    async def upload(file: UploadFile = File(...)):
        data = await file.read()
        if not data:
            raise HTTPException(400, "empty upload")
        try:
            token = save_upload(data, file.filename or "")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"kind": "upload", "id": token, "name": file.filename}

    @app.post("/api/match/analyze")
    async def analyze(req: AnalyzeRequest):
        opts = req.model_dump(exclude_none=True)
        source = opts.pop("source")

        def run(ctx):
            s = service.analyze(source, opts, ctx)
            return {"session": s["id"], "events": len(s["events"])}

        job_id = jobs.start("match-analyze", run, params={"source": source, **opts}, gpu=True)
        return {"job_id": job_id}

    @app.get("/api/match/sessions")
    def sessions(limit: int = Query(100, ge=1, le=1000)):
        return {"sessions": service.store.list(limit)}

    @app.get("/api/match/sessions/{sid}")
    def session(sid: str):
        return _session(sid)

    @app.delete("/api/match/sessions/{sid}")
    def delete_session(sid: str):
        return {"deleted": _guard(service.store.delete, sid)}

    @app.put("/api/match/sessions/{sid}/events/{event_id}/decision")
    def decide(sid: str, event_id: int, req: DecisionRequest):
        return _guard(service.decide, sid, event_id, req.model_dump(exclude_none=True))

    @app.post("/api/match/sessions/{sid}/events/{event_id}/rematch")
    def rematch(sid: str, event_id: int, req: RematchRequest):
        return _guard(service.rematch, sid, event_id, req.text, req.filters, req.k)

    @app.put("/api/match/sessions/{sid}/events/{event_id}/span")
    def span(sid: str, event_id: int, req: SpanRequest):
        return _guard(service.update_event_span, sid, event_id, req.start, req.end)

    @app.post("/api/match/sessions/{sid}/events")
    def add_event(sid: str, req: SpanRequest):
        return _guard(service.add_event, sid, req.start, req.end)

    @app.delete("/api/match/sessions/{sid}/events/{event_id}")
    def delete_event(sid: str, event_id: int):
        return _guard(service.delete_event, sid, event_id)

    @app.post("/api/match/sessions/{sid}/render")
    async def render(sid: str, req: RenderRequest | None = None):
        _session(sid)
        tail = req.tail_s if req else None

        def run(ctx):
            return service.render(sid, ctx, tail_s=tail)

        try:
            job_id = jobs.start("match-render", run, params={"session": sid}, gpu=True,
                                exclusive=f"match:{sid}")
        except JobConflict as e:
            raise HTTPException(409, detail={"message": "this session is already rendering",
                                             "job_id": e.job_id}) from e
        return {"job_id": job_id}

    @app.post("/api/match/sessions/{sid}/describe")
    async def describe(sid: str):
        _session(sid)

        def run(ctx):
            return service.describe(sid, ctx)

        try:
            job_id = jobs.start("match-describe", run, params={"session": sid}, gpu=True,
                                exclusive=f"match:{sid}")
        except JobConflict as e:
            raise HTTPException(409, detail={"message": "this session is busy (render or describe)",
                                             "job_id": e.job_id}) from e
        return {"job_id": job_id}

    @app.get("/api/match/sessions/{sid}/audio/{name}")
    def audio(sid: str, name: str):
        try:
            p = service.store.audio_path(sid, name)
        except KeyError:
            raise HTTPException(404, "audio not found") from None
        return FileResponse(p, media_type="audio/wav", filename=f"dammit_{sid}_{name}.wav",
                            content_disposition_type="inline")

    @app.get("/api/match/sessions/{sid}/peaks/{name}")
    def peaks(sid: str, name: str, buckets: int = Query(800, ge=50, le=4000)):
        try:
            p = service.store.audio_path(sid, name)
        except KeyError:
            raise HTTPException(404, "audio not found") from None
        cache = p.parent / f".peaks_{name}_{buckets}.json"
        if cache.exists() and cache.stat().st_mtime >= p.stat().st_mtime:
            return json.loads(cache.read_text(encoding="utf-8"))
        data = audio_io.compute_peaks(p, buckets)
        cache.write_text(json.dumps(data), encoding="utf-8")
        return data
