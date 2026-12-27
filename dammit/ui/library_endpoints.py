"""Library routes: roots, scan/embed jobs, search, audition, peaks.

Follows FUK's ``setup_<feature>_routes(app, *, deps)`` pattern: routes are
closures over the injected state, so this module holds no globals.

Files are only ever served by catalog id, never by a client-supplied path.
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from dammit.core import audio_io
from dammit.core.config import load_defaults, resolve_index_dir, save_library_roots
from dammit.core.gate import Gate
from dammit.core.index.catalog import Catalog
from dammit.core.index.embed_job import run_embedding
from dammit.core.index.embedder import EmbedderHolder
from dammit.core.index.playlists import Playlists
from dammit.core.index.scanner import scan_library
from dammit.core.index.search import Searcher
from dammit.core.index.ucs import UcsTable, get_table
from dammit.core.index.vectors import VectorStore
from dammit.paths import DATA_DIR
from dammit.ui.jobs import JobConflict, JobManager

INDEX_JOB = "index"   # scan and embed both write the catalog; one at a time

_MEDIA_TYPES = {
    "wav": "audio/wav", "rf64": "audio/wav", "flac": "audio/flac",
    "mp3": "audio/mpeg", "ogg": "audio/ogg", "aiff": "audio/aiff", "aifc": "audio/aiff",
}


class LibraryState:
    """Everything the library routes share. Rebuilt pieces on config reload."""

    def __init__(self, cfg: dict[str, Any] | None = None, log=print, gate: Gate | None = None):
        self.log = log
        self.cfg = cfg or load_defaults()
        self.index_dir = resolve_index_dir(self.cfg)
        self.ucs: UcsTable = get_table()
        self.catalog = Catalog(self.index_dir / "catalog.sqlite", ucs=self.ucs)
        self.catalog.sync_roots(self.cfg["library_roots"])
        self.embedders = EmbedderHolder(self.cfg, log=lambda m: log("CLAP", m), gate=gate)
        self.store = VectorStore(self.catalog, self.cfg["embed"]["model_id"],
                                 self.cfg["embed"].get("device", "auto"), gate=gate)
        self.searcher = Searcher(self.catalog, self.cfg, self.embedders, self.store)
        self.playlists = Playlists(self.catalog)
        self.peaks_dir = self.index_dir / "peaks"
        self.peaks_dir.mkdir(parents=True, exist_ok=True)

    @property
    def model_id(self) -> str:
        return self.cfg["embed"]["model_id"]

    def reload_roots(self) -> None:
        self.cfg["library_roots"] = load_defaults()["library_roots"]
        self.catalog.sync_roots(self.cfg["library_roots"])


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class Filters(BaseModel):
    catids: list[str] | None = None
    category: str | None = None
    library: str | None = None
    root_ids: list[int] | None = None
    min_duration: float | None = None
    max_duration: float | None = None
    min_sr: int | None = None
    channels: str | None = None       # mono | stereo | multi
    online_only: bool = False
    playlist_id: int | None = None    # search within one playlist (Liked included)


class SearchRequest(BaseModel):
    text: str = ""
    mode: str = "hybrid"
    filters: Filters = Field(default_factory=Filters)
    limit: int | None = None


class SimilarRequest(BaseModel):
    file_id: int
    filters: Filters = Field(default_factory=Filters)
    limit: int | None = None


class RootRequest(BaseModel):
    path: str
    label: str | None = None


class ScanRequest(BaseModel):
    root_ids: list[int] | None = None


class EmbedRequest(BaseModel):
    retry_errors: bool = False


def _filters(f: Filters | None) -> dict[str, Any]:
    return f.model_dump(exclude_none=True) if f else {}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def setup_library_routes(app: FastAPI, *, state: LibraryState, jobs: JobManager, log) -> None:

    def _start_index_job(job_type: str, fn, params: dict[str, Any], gpu: bool) -> dict[str, Any]:
        try:
            jid = jobs.start(job_type, fn, params=params, gpu=gpu, exclusive=INDEX_JOB)
        except JobConflict as e:
            raise HTTPException(409, detail={"message": "An index job is already running",
                                             "job_id": e.job_id}) from e
        return {"job_id": jid, "status": "queued"}

    # ---------------------------------------------------------------- status
    @app.get("/api/library/status")
    def library_status():
        roots = state.catalog.list_roots()
        for r in roots:
            r["exists"] = os.path.isdir(r["path"])
        try:
            vec = state.store.info()
        except Exception as e:  # noqa: BLE001
            vec = {"error": str(e)}
        emb = state.embedders.peek()
        return {
            "roots": roots,
            "stats": state.catalog.stats(state.model_id),
            "vectors": vec,
            "model_id": state.model_id,
            "model_loaded": bool(emb and emb.loaded),
            "index_dir": str(state.index_dir),
            "running_job": jobs.running(INDEX_JOB),
        }

    # ---------------------------------------------------------------- roots
    @app.get("/api/library/roots")
    def list_roots():
        return state.catalog.list_roots()

    @app.post("/api/library/roots")
    def add_root(req: RootRequest):
        path = os.path.abspath(os.path.expanduser(req.path.strip()))
        if not req.path.strip():
            raise HTTPException(400, "path is required")
        roots = list(state.cfg["library_roots"])
        if any(r["path"] == path for r in roots):
            raise HTTPException(409, "root already configured")
        roots.append({"path": path, "label": req.label or Path(path).name})
        save_library_roots(roots)
        state.reload_roots()
        return {"roots": state.catalog.list_roots(), "exists": os.path.isdir(path)}

    @app.delete("/api/library/roots")
    def remove_root(path: str = Query(...)):
        roots = [r for r in state.cfg["library_roots"] if r["path"] != path]
        if len(roots) == len(state.cfg["library_roots"]):
            raise HTTPException(404, "root not configured")
        save_library_roots(roots)
        state.reload_roots()
        return {"roots": state.catalog.list_roots()}

    # ---------------------------------------------------------------- jobs
    @app.post("/api/library/scan")
    async def start_scan(req: ScanRequest | None = None):
        root_ids = req.root_ids if req else None

        def run(ctx):
            state.reload_roots()
            results = scan_library(state.catalog, state.cfg, ctx, state.ucs, root_ids)
            return {"roots": [r.to_dict() for r in results],
                    "stats": state.catalog.stats(state.model_id)}

        return _start_index_job("scan", run, {"root_ids": root_ids}, gpu=False)

    @app.post("/api/library/embed")
    async def start_embed(req: EmbedRequest | None = None):
        retry = bool(req and req.retry_errors)

        def run(ctx):
            try:
                stats = run_embedding(state.catalog, state.embedders.get(), state.cfg,
                                      state.index_dir, ctx, retry_errors=retry)
            finally:
                state.store.invalidate()
            stats["stats"] = state.catalog.stats(state.model_id)
            return stats

        return _start_index_job("embed", run, {"retry_errors": retry}, gpu=True)

    @app.post("/api/library/unload")
    def unload_model():
        state.embedders.unload()
        return {"unloaded": True}

    # ---------------------------------------------------------------- search
    @app.post("/api/library/search")
    def search(req: SearchRequest):
        return state.searcher.search(req.text, req.mode, _filters(req.filters), req.limit)

    @app.post("/api/library/similar")
    def similar(req: SimilarRequest):
        return state.searcher.similar(req.file_id, _filters(req.filters), req.limit)

    @app.post("/api/library/search-by-audio")
    def search_by_audio(file: UploadFile = File(...), filters: str = Form("{}"),
                        limit: int | None = Form(None)):
        try:
            f = Filters(**json.loads(filters or "{}"))
        except Exception as e:
            raise HTTPException(400, f"bad filters: {e}") from e
        up_dir = DATA_DIR / "uploads"
        up_dir.mkdir(parents=True, exist_ok=True)
        suffix = Path(file.filename or "clip.wav").suffix.lower()[:8] or ".wav"
        tmp = up_dir / f"{uuid.uuid4().hex}{suffix}"
        try:
            with open(tmp, "wb") as out:
                shutil.copyfileobj(file.file, out)
            try:
                return state.searcher.by_audio(tmp, _filters(f), limit)
            except Exception as e:
                raise HTTPException(400, f"could not search by audio: {e}") from e
        finally:
            tmp.unlink(missing_ok=True)

    # ---------------------------------------------------------------- files
    @app.get("/api/library/file/{file_id}")
    def file_detail(file_id: int):
        d = state.catalog.get_file_detail(file_id)
        if d is None:
            raise HTTPException(404, "file not found")
        ucs = state.ucs.lookup(d.get("ucs_catid"))
        d["ucs_explanation"] = ucs.explanation if ucs else None
        d["playable"] = audio_io.browser_playable(d.get("container"), d.get("codec"),
                                                  d.get("channels"))
        return d

    def _resolve(file_id: int) -> tuple[Path, dict[str, Any]]:
        res = state.catalog.file_path(file_id)
        if res is None:
            raise HTTPException(404, "file not found")
        path, info = res
        if not path.is_file():
            raise HTTPException(410, "file is offline or missing")
        return path, info

    @app.get("/api/library/audio/{file_id}")
    def audio(file_id: int, transcode: bool = False):
        path, info = _resolve(file_id)
        container = (info.get("container") or "").lower()
        playable = audio_io.browser_playable(container, info.get("codec"), info.get("channels"))
        if transcode or not playable:
            return StreamingResponse(audio_io.stream_wav16(path), media_type="audio/wav")
        return FileResponse(path, media_type=_MEDIA_TYPES.get(container, "application/octet-stream"))

    @app.get("/api/library/peaks/{file_id}")
    def peaks(file_id: int, buckets: int = Query(600, ge=50, le=4000)):
        path, info = _resolve(file_id)
        cache = state.peaks_dir / f"{file_id}_{info.get('quick_hash') or 'x'}_{buckets}.json"
        if cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
        try:
            data = audio_io.compute_peaks(path, buckets)
        except Exception as e:
            raise HTTPException(422, f"could not decode: {e}") from e
        cache.write_text(json.dumps(data), encoding="utf-8")
        return data

    # ---------------------------------------------------------------- facets
    @app.get("/api/library/ucs-tree")
    def ucs_tree():
        return state.catalog.ucs_tree()

    @app.get("/api/library/libraries")
    def libraries():
        return state.catalog.libraries()

    @app.get("/api/library/ucs-table")
    def ucs_table():
        return [
            {"catid": r.catid, "category": r.category, "subcategory": r.subcategory,
             "explanation": r.explanation}
            for r in state.ucs.rows
        ]
