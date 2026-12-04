"""Playlist routes: Liked + user playlists over catalog file ids.

Search inside a playlist goes through the normal search routes with
``filters.playlist_id``. ``/items`` is the ordered browse view.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from dammit.core.index.playlists import NotFound, PlaylistError, Playlists
from dammit.ui.library_endpoints import Filters, _filters


class CreateRequest(BaseModel):
    name: str
    description: str | None = None
    file_ids: list[int] = Field(default_factory=list)
    t: float | None = None


class UpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None


class ItemsRequest(BaseModel):
    file_ids: list[int]
    t: float | None = None


class MoveRequest(BaseModel):
    file_id: int
    before_id: int | None = None


class BrowseRequest(BaseModel):
    filters: Filters = Field(default_factory=Filters)


def setup_playlist_routes(app: FastAPI, *, playlists: Playlists) -> None:

    def guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except NotFound as e:
            raise HTTPException(404, str(e)) from e
        except PlaylistError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/library/playlists")
    def list_playlists():
        return {"playlists": playlists.list(), "liked_id": playlists.liked_id}

    @app.post("/api/library/playlists")
    def create_playlist(req: CreateRequest):
        return guard(playlists.create, req.name, req.description, req.file_ids, req.t)

    @app.patch("/api/library/playlists/{playlist_id}")
    def update_playlist(playlist_id: int, req: UpdateRequest):
        return guard(playlists.update, playlist_id, name=req.name, description=req.description)

    @app.delete("/api/library/playlists/{playlist_id}")
    def delete_playlist(playlist_id: int):
        guard(playlists.delete, playlist_id)
        return {"deleted": playlist_id}

    @app.post("/api/library/playlists/{playlist_id}/browse")
    def browse_playlist(playlist_id: int, req: BrowseRequest | None = None):
        f = _filters(req.filters) if req else {}
        f.pop("playlist_id", None)
        results = guard(playlists.items, playlist_id, f)
        return {"playlist": playlists.get(playlist_id), "mode": "playlist", "results": results,
                "suggestions": [], "notes": []}

    @app.post("/api/library/playlists/{playlist_id}/add")
    def add_items(playlist_id: int, req: ItemsRequest):
        added = guard(playlists.add, playlist_id, req.file_ids, req.t)
        return {"added": added, "playlist": playlists.get(playlist_id)}

    @app.post("/api/library/playlists/{playlist_id}/remove")
    def remove_items(playlist_id: int, req: ItemsRequest):
        removed = guard(playlists.remove, playlist_id, req.file_ids)
        return {"removed": removed, "playlist": playlists.get(playlist_id)}

    @app.post("/api/library/playlists/{playlist_id}/move")
    def move_item(playlist_id: int, req: MoveRequest):
        guard(playlists.move, playlist_id, req.file_id, req.before_id)
        return {"ok": True}

    @app.get("/api/library/file/{file_id}/playlists")
    def file_playlists(file_id: int):
        return {"playlist_ids": playlists.memberships(file_id)}
