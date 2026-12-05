"""DAMMIT web server (FastAPI). Started by ./start.sh on 127.0.0.1:8001.

Core routes live here (health, config, job progress/status/cancel). Feature
routes come from ``setup_<feature>_routes`` modules:

    library_endpoints.py   roots, scan/embed jobs, search, audition, peaks
    playlist_endpoints.py  Liked + playlists (saved sounds)
    export_endpoints.py    copy library files / playlists out to a folder
    (M2) generate_endpoints.py, (M3) match_endpoints.py, (M4) mix_endpoints.py
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

# Allow `python dammit/ui/dammit_web_server.py` without an installed package.
_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from dammit import __version__
from dammit.core.config import load_defaults
from dammit.core.engines.service import GenerateService
from dammit.core.match.service import MatchService
from dammit.core.mix.service import MixService
from dammit.paths import CONFIG_DIR, UI_DIR
from dammit.ui.dammit_logger import log
from dammit.ui.export_endpoints import setup_export_routes
from dammit.ui.generate_endpoints import setup_generate_routes
from dammit.ui.jobs import JobManager, install_output_capture
from dammit.ui.library_endpoints import LibraryState, setup_library_routes
from dammit.ui.match_endpoints import setup_match_routes
from dammit.ui.mix_endpoints import setup_mix_routes
from dammit.ui.playlist_endpoints import setup_playlist_routes

# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------

log.header(f"DAMMIT {__version__} — Diffusion Audio Matching, Mixing & Indexing Toolkit")

if not (CONFIG_DIR / "defaults.json").exists():
    log.warning("Config", f"{CONFIG_DIR / 'defaults.json'} not found — using built-in "
                "defaults. Run ./setup.sh to create it.")

CFG = load_defaults()
jobs = JobManager(log=log)
install_output_capture(jobs)
library = LibraryState(CFG, log=log.info)
log.info("Index", f"catalog: {library.catalog.db_path}")
log.info("Index", f"roots: {len(CFG['library_roots'])} configured")
generator = GenerateService(CFG, catalog=library.catalog, log=log.info)
log.info("Generate", f"{len(generator.models)} model(s) in models.json; "
         f"outputs: {generator.store.root}")
matcher = MatchService(CFG, library, generator, log=log.info)
log.info("Match", f"sessions: {matcher.store.root}; demucs: "
         f"{'found' if matcher.separator.available else 'missing (matching the full mix)'}")
mixer = MixService(CFG, matcher, log=log.info)

# GET polls / SSE streams to these paths are noise in the access log.
_QUIET_ACCESS_PATHS = ("/api/progress/", "/api/status", "/api/library/peaks/",
                       "/api/library/status", "/api/generate/peaks/")


class _PollAccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        return not ('"GET ' in msg and any(p in msg for p in _QUIET_ACCESS_PATHS))


@asynccontextmanager
async def _lifespan(app: FastAPI):
    logging.getLogger("uvicorn.access").addFilter(_PollAccessLogFilter())
    yield


app = FastAPI(title="DAMMIT API", version=__version__, lifespan=_lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])


# ---------------------------------------------------------------------------
# Core routes
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    return {"status": "ok", "version": __version__}


@app.get("/api/config/defaults")
def config_defaults():
    return load_defaults()


@app.get("/api/jobs")
def list_jobs(type: str | None = None):
    return jobs.list(type)


@app.get("/api/status/{job_id}")
def job_status(job_id: str):
    rec = jobs.get(job_id)
    if rec is None:
        raise HTTPException(404, "Job not found")
    return rec


@app.post("/api/cancel/{job_id}")
def cancel_job(job_id: str):
    if jobs.get(job_id) is None:
        raise HTTPException(404, "Job not found")
    if not jobs.cancel(job_id):
        return {"message": "Job already finished"}
    return {"message": "Cancellation requested"}


@app.get("/api/progress/{job_id}")
async def stream_progress(job_id: str):
    """Server-Sent Events: the full job record whenever it changes."""
    if jobs.get(job_id) is None:
        raise HTTPException(404, "Job not found")

    async def events():
        last = None
        idle = 0
        max_idle = 1200          # 10 minutes with no change at 0.5 s polls
        while idle < max_idle:
            rec = jobs.get(job_id)
            if rec is None:
                break
            stamp = (rec["updated_at"], rec["status"])
            if stamp != last:
                last = stamp
                idle = 0
                yield f"data: {json.dumps(rec, default=str)}\n\n"
            else:
                idle += 1
            if rec["status"] in ("complete", "failed", "cancelled"):
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/debug/demo-job")
async def demo_job(seconds: float = 5.0):
    """A dummy job that exercises progress, console capture and cancel end to end."""

    def run(ctx):
        steps = 20
        for i in range(steps):
            ctx.check_cancel()
            print(f"demo step {i + 1}/{steps}")
            ctx.progress(i + 1, steps, "demo")
            time.sleep(seconds / steps)
        return {"message": "demo finished"}

    return {"job_id": jobs.start("demo", run, params={"seconds": seconds}), "status": "queued"}


setup_library_routes(app, state=library, jobs=jobs, log=log)
setup_playlist_routes(app, playlists=library.playlists)
setup_export_routes(app, state=library, playlists=library.playlists, jobs=jobs, log=log)
setup_generate_routes(app, service=generator, jobs=jobs, log=log)
setup_match_routes(app, service=matcher, jobs=jobs, log=log)
setup_mix_routes(app, service=mixer, jobs=jobs, log=log)

# A production build (bun run build) is served from the backend directly, so
# the app works without the Vite dev server.
_DIST = UI_DIR / "dist"
if _DIST.is_dir():
    app.mount("/", StaticFiles(directory=_DIST, html=True), name="ui")


if __name__ == "__main__":
    host = os.environ.get("DAMMIT_HOST", "127.0.0.1")
    port = int(os.environ.get("DAMMIT_PORT", "8001"))
    log.info("Server", f"listening on http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")
