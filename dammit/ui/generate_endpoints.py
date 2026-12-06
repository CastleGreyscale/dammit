"""Generate tab routes (M2): DiffSynth audio models, generation jobs, and history.

Every generation is a ``gpu=True`` job, so it waits behind an embed run, and
it shares the ``generate`` exclusive slot so two generations never fight over
one cached pipeline. Inputs are referenced by catalog id, generation id or
upload token, never by a client-supplied path.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from dammit.core import audio_io
from dammit.core.engines.inputs import resolve_path, save_upload
from dammit.core.engines.service import GenerateService
from dammit.ui.jobs import JobConflict, JobManager

GENERATE_JOB = "generate"


class InputRef(BaseModel):
    kind: str                       # library | generation | upload
    id: str | int
    start: float | None = None
    end: float | None = None
    name: str | None = None


class GenerateRequest(BaseModel):
    model: str
    mode: str = "t2a"
    prompt: str = ""
    negative_prompt: str | None = None
    duration: float | None = None
    seed: int | None = None
    steps: int | None = None
    cfg_scale: float | None = None
    strength: float | None = None
    regions: list[list[float]] | None = None
    input: InputRef | None = None
    vram_preset: str | None = None
    batch: int = Field(1, ge=1, le=8)


def _info(path) -> dict[str, Any]:
    import soundfile as sf

    try:
        i = sf.info(str(path))
    except Exception:  # noqa: BLE001 - unreadable → let the transcoder report it
        return {"codec": None, "channels": None, "duration": None}
    sub = (i.subtype or "").upper()
    codec = "float" if sub.startswith(("FLOAT", "DOUBLE")) else (
        "pcm" if sub.startswith("PCM") else sub.lower())
    return {"codec": codec, "channels": i.channels, "duration": i.duration}


def setup_generate_routes(app: FastAPI, *, service: GenerateService, jobs: JobManager, log) -> None:

    @app.get("/api/generate/models")
    def models():
        service.reload_models()
        # The backend module imports nothing heavy at top level, so this is cheap.
        from dammit.core.engines.diffsynth_backend import DEFAULT_PRESETS

        presets = {k: v.get("label", k) for k, v in DEFAULT_PRESETS.items()}
        presets.update({k: v.get("label", k) for k, v in
                        service.cfg.get("generate", {}).get("vram", {}).get("presets", {}).items()})
        return {
            "models": service.list_models(),
            "loaded": service.loaded(),
            "vram_presets": presets,
            "vram_preset": service.cfg.get("generate", {}).get("vram", {}).get("preset", "low"),
            "running_job": jobs.running(GENERATE_JOB),
        }

    @app.post("/api/generate")
    async def generate(req: GenerateRequest):
        if req.model not in service.models:
            raise HTTPException(404, f"unknown model '{req.model}'")
        request = req.model_dump(exclude_none=True)
        batch = request.pop("batch", 1)

        def run(ctx):
            outs = []
            for i in range(batch):
                ctx.check_cancel()
                r = dict(request)
                if batch > 1:
                    ctx.log(f"Batch {i + 1}/{batch}")
                    # A fixed seed would make every take identical; step it.
                    if r.get("seed") is not None:
                        r["seed"] = int(r["seed"]) + i
                outs.append(service.run(r, ctx)["generation"])
            return {"generations": outs, "generation": outs[-1] if outs else None}

        try:
            job_id = jobs.start("generate", run, params={**request, "batch": batch},
                                gpu=True, exclusive=GENERATE_JOB)
        except JobConflict as e:
            raise HTTPException(409, detail={"message": "a generation is already running",
                                             "job_id": e.job_id}) from e
        return {"job_id": job_id}

    @app.post("/api/generate/upload")
    async def upload(file: UploadFile = File(...)):
        data = await file.read()
        if not data:
            raise HTTPException(400, "empty upload")
        try:
            token = save_upload(data, file.filename or "")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        path, _ = resolve_path({"kind": "upload", "id": token})
        info = _info(path)
        if info["duration"] is None:
            raise HTTPException(400, "could not read that audio file")
        return {"kind": "upload", "id": token, "name": file.filename,
                "duration": info["duration"], "channels": info["channels"]}

    @app.get("/api/generate/upload/{token}/audio")
    def upload_audio(token: str):
        try:
            path, _ = resolve_path({"kind": "upload", "id": token})
        except KeyError:
            raise HTTPException(404, "upload not found") from None
        info = _info(path)
        if not audio_io.browser_playable(path.suffix.lstrip(".").lower(), info["codec"],
                                         info["channels"]):
            return StreamingResponse(audio_io.stream_wav16(path), media_type="audio/wav")
        return FileResponse(path)

    @app.get("/api/generate/upload/{token}/peaks")
    def upload_peaks(token: str, buckets: int = Query(600, ge=50, le=4000)):
        try:
            path, _ = resolve_path({"kind": "upload", "id": token})
        except KeyError:
            raise HTTPException(404, "upload not found") from None
        try:
            return audio_io.compute_peaks(path, buckets)
        except Exception as e:
            raise HTTPException(422, f"could not decode: {e}") from e

    @app.post("/api/generate/unload")
    def unload():
        return {"unloaded": service.unload()}

    # ------------------------------------------------------------ history
    @app.get("/api/generate/history")
    def history(limit: int = Query(200, ge=1, le=2000)):
        return {"generations": service.store.list(limit)}

    def _meta(gen_id: str) -> dict[str, Any]:
        try:
            return service.store.get(gen_id)
        except KeyError:
            raise HTTPException(404, "generation not found") from None

    @app.get("/api/generate/item/{gen_id}")
    def item(gen_id: str):
        return _meta(gen_id)

    @app.delete("/api/generate/item/{gen_id}")
    def delete(gen_id: str):
        try:
            ok = service.store.delete(gen_id)
        except KeyError:
            raise HTTPException(404, "generation not found") from None
        return {"deleted": ok}

    @app.get("/api/generate/audio/{gen_id}")
    def audio(gen_id: str):
        try:
            path = service.store.audio_path(gen_id)
        except KeyError:
            raise HTTPException(404, "generation not found") from None
        return FileResponse(path, media_type="audio/wav",
                            filename=f"dammit_{gen_id}.wav", content_disposition_type="inline")

    @app.get("/api/generate/peaks/{gen_id}")
    def peaks(gen_id: str, buckets: int = Query(600, ge=50, le=4000)):
        try:
            path = service.store.audio_path(gen_id)
        except KeyError:
            raise HTTPException(404, "generation not found") from None
        cache = path.parent / f"peaks_{buckets}.json"
        if cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
        data = audio_io.compute_peaks(path, buckets)
        cache.write_text(json.dumps(data), encoding="utf-8")
        return data
