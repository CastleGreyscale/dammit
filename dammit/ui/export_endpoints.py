"""Export routes: copy library files (by id, or a whole playlist) to a folder.

The destination is the one client-supplied path the server accepts, and only
to *write copies of catalog files into* — sources are still resolved by id.
``/api/fs/dirs`` lists folder names (no files) so the UI can browse to a
destination; it has the same trust model as adding a library root, which also
takes a server path. With ``./start.sh --lan`` both are open to the LAN.
"""

from __future__ import annotations

import os

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from dammit.core.index.export import (
    CONFLICTS,
    LAYOUTS,
    ExportError,
    export_files,
    list_dirs,
    resolve_dest,
)
from dammit.core.index.playlists import NotFound, Playlists
from dammit.ui.jobs import JobConflict, JobManager
from dammit.ui.library_endpoints import LibraryState

EXPORT_JOB = "export"   # one export at a time; it only reads the catalog, so no index slot


class ExportRequest(BaseModel):
    file_ids: list[int] = Field(default_factory=list)
    playlist_id: int | None = None       # export the whole playlist, in its order
    dest: str
    subfolder: str | None = None
    layout: str = "flat"                 # flat | folders
    conflict: str = "rename"             # rename | skip | overwrite


def setup_export_routes(app: FastAPI, *, state: LibraryState, playlists: Playlists,
                        jobs: JobManager, log) -> None:

    @app.get("/api/fs/dirs")
    def dirs(path: str = "", hidden: bool = False):
        try:
            return list_dirs(path, hidden=hidden)
        except ExportError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/library/export")
    async def start_export(req: ExportRequest):
        if req.layout not in LAYOUTS or req.conflict not in CONFLICTS:
            raise HTTPException(400, f"layout ∈ {LAYOUTS}, conflict ∈ {CONFLICTS}")
        try:
            dest = resolve_dest(req.dest, req.subfolder)
        except ExportError as e:
            raise HTTPException(400, str(e)) from e
        existing = dest
        while not existing.exists() and existing != existing.parent:
            existing = existing.parent
        if not os.access(existing, os.W_OK):
            raise HTTPException(400, f"{existing} is not writable")
        ids = list(req.file_ids)
        if req.playlist_id is not None:
            try:
                # Snapshot now: the list exported is the one the user was looking at.
                ids += [r["id"] for r in playlists.items(req.playlist_id)]
            except NotFound as e:
                raise HTTPException(404, str(e)) from e
        if not ids:
            raise HTTPException(400, "nothing to export")
        roots = [r["path"] for r in state.cfg["library_roots"]]

        def run(ctx):
            return export_files(state.catalog, ids, dest, ctx, layout=req.layout,
                                conflict=req.conflict, library_roots=roots)

        params = {"dest": str(dest), "n": len(ids), "playlist_id": req.playlist_id,
                  "layout": req.layout, "conflict": req.conflict}
        try:
            jid = jobs.start("export", run, params=params, gpu=False, exclusive=EXPORT_JOB)
        except JobConflict as e:
            raise HTTPException(409, detail={"message": "An export is already running",
                                             "job_id": e.job_id}) from e
        return {"job_id": jid, "status": "queued", "dest": str(dest), "n": len(ids)}
