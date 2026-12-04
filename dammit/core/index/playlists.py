"""Saved sounds: a built-in "Liked" collection plus user playlists.

Modelled on music-library apps: a heart toggles Liked, and "Save in…" toggles
a sound's membership in any playlist. Liked is a playlist like any other
(``kind='liked'``), so one set of item operations covers both. The only
differences: it can't be renamed or deleted, and it lists newest-first (like
Liked Songs), so it isn't reordered by hand.

Tables live in the catalog DB (schema in catalog.py) because items reference
catalog file ids. That lets search filter by playlist in the same SQL as every
other filter, and a moved file stays in its playlists. If the catalog is deleted,
the playlists go with it.

A playlist is a set: a file is in it at most once. Order is a REAL ``position``
renumbered on every move. Playlists are hand-built (hundreds to low thousands of
items), so a full renumber in one transaction costs nothing and keeps the logic
simple.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any

from dammit.core.index.catalog import Catalog

LIKED = "liked"
USER = "user"
MAX_NAME = 120


class PlaylistError(ValueError):
    """Bad request against a playlist (unknown id, protected Liked, bad name)."""


class NotFound(PlaylistError):
    pass


def _clean_name(name: str | None) -> str:
    n = " ".join((name or "").split())
    if not n:
        raise PlaylistError("name is required")
    return n[:MAX_NAME]


class Playlists:
    def __init__(self, catalog: Catalog):
        self.catalog = catalog
        c = catalog.conn()
        with c:
            c.execute(
                "INSERT INTO playlists(name, kind, created, updated)"
                " SELECT 'Liked', ?, ?, ? WHERE NOT EXISTS"
                " (SELECT 1 FROM playlists WHERE kind=?)",
                (LIKED, time.time(), time.time(), LIKED),
            )

    # ------------------------------------------------------------------ playlists
    @property
    def liked_id(self) -> int:
        return int(self.catalog.conn().execute(
            "SELECT id FROM playlists WHERE kind=?", (LIKED,)).fetchone()[0])

    def list(self) -> list[dict[str, Any]]:
        """Every playlist with item count and total duration; Liked first, then by name."""
        rows = self.catalog.conn().execute(
            "SELECT p.id, p.name, p.kind, p.description, p.created, p.updated,"
            " count(pi.file_id) AS n, coalesce(sum(f.duration), 0) AS duration"
            " FROM playlists p LEFT JOIN playlist_items pi ON pi.playlist_id=p.id"
            " LEFT JOIN files f ON f.id=pi.file_id"
            " GROUP BY p.id ORDER BY p.kind=? DESC, p.name COLLATE NOCASE, p.id",
            (LIKED,),
        )
        return [dict(r) for r in rows]

    def get(self, playlist_id: int) -> dict[str, Any]:
        for p in self.list():
            if p["id"] == playlist_id:
                return p
        raise NotFound(f"playlist {playlist_id} not found")

    def _require(self, playlist_id: int) -> str:
        row = self.catalog.conn().execute(
            "SELECT kind FROM playlists WHERE id=?", (playlist_id,)).fetchone()
        if row is None:
            raise NotFound(f"playlist {playlist_id} not found")
        return row["kind"]

    def create(self, name: str, description: str | None = None,
               file_ids: Sequence[int] = (), t: float | None = None) -> dict[str, Any]:
        name = _clean_name(name)
        now = time.time()
        c = self.catalog.conn()
        with c:
            pid = int(c.execute(
                "INSERT INTO playlists(name, kind, description, created, updated)"
                " VALUES (?,?,?,?,?)", (name, USER, description, now, now)).lastrowid)
        if file_ids:
            self.add(pid, file_ids, t=t)
        return self.get(pid)

    def update(self, playlist_id: int, *, name: str | None = None,
               description: str | None = None) -> dict[str, Any]:
        if self._require(playlist_id) == LIKED:
            raise PlaylistError("Liked can't be renamed")
        c = self.catalog.conn()
        with c:
            if name is not None:
                c.execute("UPDATE playlists SET name=? WHERE id=?",
                          (_clean_name(name), playlist_id))
            if description is not None:
                c.execute("UPDATE playlists SET description=? WHERE id=?",
                          (description.strip() or None, playlist_id))
            c.execute("UPDATE playlists SET updated=? WHERE id=?", (time.time(), playlist_id))
        return self.get(playlist_id)

    def delete(self, playlist_id: int) -> None:
        if self._require(playlist_id) == LIKED:
            raise PlaylistError("Liked can't be deleted")
        c = self.catalog.conn()
        with c:
            c.execute("DELETE FROM playlist_items WHERE playlist_id=?", (playlist_id,))
            c.execute("DELETE FROM playlists WHERE id=?", (playlist_id,))

    # ------------------------------------------------------------------ items
    def add(self, playlist_id: int, file_ids: Sequence[int], t: float | None = None) -> int:
        """Append files not already present (in the order given). Returns how many were new.

        ``t`` is the audition start to remember. It is only kept when adding a
        single file, because a batch has no single match time.
        """
        self._require(playlist_id)
        ids = list(dict.fromkeys(int(i) for i in file_ids))
        if not ids:
            return 0
        c = self.catalog.conn()
        known = {r[0] for r in c.execute(
            f"SELECT id FROM files WHERE id IN ({','.join('?' * len(ids))})", ids)}
        missing = [i for i in ids if i not in known]
        if missing:
            raise NotFound(f"file {missing[0]} not found")
        keep_t = t if len(ids) == 1 else None
        now = time.time()
        with c:
            pos = c.execute("SELECT coalesce(max(position), -1) FROM playlist_items"
                            " WHERE playlist_id=?", (playlist_id,)).fetchone()[0]
            added = 0
            for fid in ids:
                cur = c.execute(
                    "INSERT OR IGNORE INTO playlist_items(playlist_id, file_id, position, t, added)"
                    " VALUES (?,?,?,?,?)", (playlist_id, fid, pos + 1, keep_t, now))
                if cur.rowcount:
                    pos += 1
                    added += 1
            c.execute("UPDATE playlists SET updated=? WHERE id=?", (now, playlist_id))
        return added

    def remove(self, playlist_id: int, file_ids: Sequence[int]) -> int:
        self._require(playlist_id)
        ids = [int(i) for i in file_ids]
        if not ids:
            return 0
        c = self.catalog.conn()
        with c:
            n = c.execute(
                f"DELETE FROM playlist_items WHERE playlist_id=? AND file_id IN"
                f" ({','.join('?' * len(ids))})", [playlist_id, *ids]).rowcount
            c.execute("UPDATE playlists SET updated=? WHERE id=?", (time.time(), playlist_id))
        return n

    def move(self, playlist_id: int, file_id: int, before_id: int | None) -> None:
        """Move ``file_id`` to sit before ``before_id`` (None = to the end)."""
        if self._require(playlist_id) == LIKED:
            raise PlaylistError("Liked is ordered by date added")
        c = self.catalog.conn()
        order = [r[0] for r in c.execute(
            "SELECT file_id FROM playlist_items WHERE playlist_id=? ORDER BY position, added",
            (playlist_id,))]
        if file_id not in order:
            raise NotFound(f"file {file_id} is not in this playlist")
        if before_id == file_id:
            return
        order.remove(file_id)
        if before_id is None:
            order.append(file_id)
        elif before_id in order:
            order.insert(order.index(before_id), file_id)
        else:
            raise NotFound(f"file {before_id} is not in this playlist")
        with c:
            c.executemany("UPDATE playlist_items SET position=? WHERE playlist_id=? AND file_id=?",
                          [(i, playlist_id, fid) for i, fid in enumerate(order)])
            c.execute("UPDATE playlists SET updated=? WHERE id=?", (time.time(), playlist_id))

    def memberships(self, file_id: int) -> list[int]:
        """Ids of every playlist (Liked included) that holds this file."""
        return [r[0] for r in self.catalog.conn().execute(
            "SELECT playlist_id FROM playlist_items WHERE file_id=?", (file_id,))]

    def items(self, playlist_id: int, filters: dict[str, Any] | None = None
              ) -> list[dict[str, Any]]:
        """Hydrated rows in playlist order, missing/offline files included.

        Each row carries ``match_t`` (the saved audition start), so the list
        plays exactly like a search result, plus ``added``.
        """
        kind = self._require(playlist_id)
        where, params = self.catalog._filter_sql(filters, include_unavailable=True)
        order = "pi.added DESC, pi.position DESC" if kind == LIKED else "pi.position, pi.added"
        rows = list(self.catalog.conn().execute(
            f"SELECT pi.file_id, pi.t, pi.added FROM playlist_items pi"
            f" JOIN files f ON f.id=pi.file_id JOIN roots r ON r.id=f.root_id"
            f" LEFT JOIN meta m ON m.file_id=f.id"
            f" WHERE pi.playlist_id=? AND {where} ORDER BY {order}",
            [playlist_id, *params]))
        hydrated = {r["id"]: r for r in self.catalog.get_files([r["file_id"] for r in rows])}
        out = []
        for r in rows:
            h = hydrated.get(r["file_id"])
            if h is not None:
                out.append({**h, "match_t": r["t"], "added": r["added"], "score": None})
        return out
