"""SQLite catalog for the sound library.

One database file under ``index_dir``. WAL mode so searches run while a scan
or embed job is writing. Connections are per-thread (sqlite3 objects must not
cross threads); the scanner and embedder write from their single job thread.

Paths are stored relative to their root. A root whose path disappears (an
unplugged drive, an unmounted NAS share) is marked offline and its rows are
kept, so a library spread over removable drives doesn't get re-indexed every
time one is absent.

Embeddings live in .npy shards (see vectors.py); this DB only records which
shard row belongs to which file window, and ``embed_state`` records which
version of a file (by quick_hash) was embedded. A file that changes on disk
gets a new quick_hash and its old vectors stop being valid without any
shard rewrite.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dammit.core.index.fields import DescriptiveFields
from dammit.core.index.metadata import AudioMeta
from dammit.core.index.ucs import UcsTable

# Additive tables (CREATE IF NOT EXISTS) don't bump this: an older DAMMIT
# opening a newer catalog just ignores tables it doesn't know.
SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_info (version INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS roots (
    id          INTEGER PRIMARY KEY,
    path        TEXT UNIQUE NOT NULL,
    label       TEXT,
    enabled     INTEGER NOT NULL DEFAULT 1,
    online      INTEGER NOT NULL DEFAULT 0,
    last_scan   REAL
);

CREATE TABLE IF NOT EXISTS files (
    id          INTEGER PRIMARY KEY,
    root_id     INTEGER NOT NULL REFERENCES roots(id),
    rel_path    TEXT NOT NULL,
    filename    TEXT NOT NULL,
    size        INTEGER,
    mtime_ns    INTEGER,
    quick_hash  TEXT,
    container   TEXT,
    codec       TEXT,
    sr          INTEGER,
    channels    INTEGER,
    bits        INTEGER,
    frames      INTEGER,
    duration    REAL,
    status      TEXT NOT NULL DEFAULT 'ok',   -- ok | missing | error
    error       TEXT,
    scanned_at  REAL,
    UNIQUE (root_id, rel_path)
);
CREATE INDEX IF NOT EXISTS files_hash   ON files(quick_hash);
CREATE INDEX IF NOT EXISTS files_status ON files(status);

CREATE TABLE IF NOT EXISTS meta (
    file_id          INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    description      TEXT,
    fx_name          TEXT,
    keywords         TEXT,
    library          TEXT,
    manufacturer     TEXT,
    ucs_catid        TEXT,
    ucs_category     TEXT,
    ucs_subcategory  TEXT,
    ucs_source       TEXT,
    user_category    TEXT,
    creator_id       TEXT,
    source_id        TEXT,
    originator       TEXT,
    originator_ref   TEXT,
    origination_date TEXT,
    time_reference   INTEGER,
    coding_history   TEXT,
    ixml             TEXT,   -- JSON
    tags             TEXT    -- JSON
);
CREATE INDEX IF NOT EXISTS meta_catid    ON meta(ucs_catid);
CREATE INDEX IF NOT EXISTS meta_category ON meta(ucs_category);
CREATE INDEX IF NOT EXISTS meta_library  ON meta(library);

CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    filename, description, fx_name, ucs, keywords, library,
    tokenize = "unicode61 remove_diacritics 2"
);

CREATE VIRTUAL TABLE IF NOT EXISTS ucs_fts USING fts5(
    catid UNINDEXED, category, subcategory, explanation, synonyms,
    tokenize = "unicode61 remove_diacritics 2"
);

CREATE TABLE IF NOT EXISTS embed_shards (
    id        INTEGER PRIMARY KEY,
    model_id  TEXT NOT NULL,
    path      TEXT NOT NULL,
    rows      INTEGER NOT NULL,
    dim       INTEGER NOT NULL,
    created   REAL
);

CREATE TABLE IF NOT EXISTS embed_state (
    file_id    INTEGER NOT NULL,
    model_id   TEXT NOT NULL,
    quick_hash TEXT,
    n_windows  INTEGER,
    status     TEXT NOT NULL,     -- ok | error
    error      TEXT,
    updated    REAL,
    PRIMARY KEY (file_id, model_id)
);

CREATE TABLE IF NOT EXISTS embeddings (
    file_id    INTEGER NOT NULL,
    model_id   TEXT NOT NULL,
    window_idx INTEGER NOT NULL,
    t_start    REAL NOT NULL,
    shard_id   INTEGER NOT NULL,
    row        INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS embeddings_file ON embeddings(file_id, model_id);

-- Saved sounds. Items reference file ids, which survive moves and renames
-- (see move_file), so a playlist follows a library that gets reorganised.
CREATE TABLE IF NOT EXISTS playlists (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'user',   -- liked | user
    description TEXT,
    created     REAL,
    updated     REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS playlists_one_liked ON playlists(kind) WHERE kind='liked';

CREATE TABLE IF NOT EXISTS playlist_items (
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    position    REAL NOT NULL,
    t           REAL,          -- audition start (the match_t it was saved from)
    added       REAL,
    PRIMARY KEY (playlist_id, file_id)
);
CREATE INDEX IF NOT EXISTS playlist_items_file  ON playlist_items(file_id);
CREATE INDEX IF NOT EXISTS playlist_items_order ON playlist_items(playlist_id, position);
"""

# Columns returned for result lists (no big JSON blobs).
_LIST_COLS = """
    f.id, f.root_id, f.rel_path, f.filename, f.size, f.container, f.codec, f.sr,
    f.channels, f.bits, f.frames, f.duration, f.status, f.quick_hash,
    r.path AS root_path, r.label AS root_label, r.online AS root_online,
    m.description, m.fx_name, m.keywords, m.library, m.manufacturer,
    m.ucs_catid, m.ucs_category, m.ucs_subcategory, m.ucs_source,
    m.user_category, m.creator_id, m.source_id,
    EXISTS (SELECT 1 FROM playlist_items pi JOIN playlists p ON p.id=pi.playlist_id
            WHERE pi.file_id=f.id AND p.kind='liked') AS liked
"""

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


@dataclass
class ParsedFile:
    """One scanned file, ready to write."""
    root_id: int
    rel_path: str
    size: int
    mtime_ns: int
    quick_hash: str
    meta: AudioMeta | None
    fields: DescriptiveFields | None
    error: str | None = None
    file_id: int | None = None   # set when updating an existing row


def fts_tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text or "")


def _split_camel(s: str) -> str:
    """DOORWood -> 'DOOR Wood' so FTS matches either half of a CatID."""
    return re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])|(?<=[a-z])(?=[A-Z])", " ", s)


class Catalog:
    def __init__(self, db_path: Path | str, ucs: UcsTable | None = None):
        self.db_path = str(db_path)
        self._local = threading.local()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = self.conn()
        conn.executescript(_SCHEMA)
        row = conn.execute("SELECT version FROM schema_info").fetchone()
        if row is None:
            conn.execute("INSERT INTO schema_info(version) VALUES (?)", (SCHEMA_VERSION,))
        elif row[0] > SCHEMA_VERSION:
            raise RuntimeError(
                f"Catalog {self.db_path} is schema v{row[0]}; this DAMMIT knows v{SCHEMA_VERSION}."
            )
        conn.commit()
        if ucs is not None:
            self.load_ucs(ucs)

    # ------------------------------------------------------------------ infra
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.db_path, timeout=30.0)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.conn = c
        return c

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    def load_ucs(self, ucs: UcsTable) -> None:
        c = self.conn()
        n = c.execute("SELECT count(*) FROM ucs_fts").fetchone()[0]
        if n == len(ucs.rows):
            return
        with c:
            c.execute("DELETE FROM ucs_fts")
            c.executemany(
                "INSERT INTO ucs_fts(catid, category, subcategory, explanation, synonyms)"
                " VALUES (?,?,?,?,?)",
                [(r.catid, r.category, r.subcategory, r.explanation, " ".join(r.synonyms))
                 for r in ucs.rows],
            )

    # ------------------------------------------------------------------ roots
    def sync_roots(self, roots: Sequence[dict[str, str]]) -> list[dict[str, Any]]:
        """Make the roots table match config. Roots dropped from config are
        disabled (hidden from search), not deleted — re-adding one restores it."""
        c = self.conn()
        wanted = {r["path"]: r.get("label") or Path(r["path"]).name for r in roots}
        with c:
            for path, label in wanted.items():
                c.execute(
                    "INSERT INTO roots(path, label, enabled) VALUES (?,?,1) "
                    "ON CONFLICT(path) DO UPDATE SET label=excluded.label, enabled=1",
                    (path, label),
                )
            existing = c.execute("SELECT id, path FROM roots").fetchall()
            for row in existing:
                if row["path"] not in wanted:
                    c.execute("UPDATE roots SET enabled=0 WHERE id=?", (row["id"],))
        return self.list_roots()

    def list_roots(self, enabled_only: bool = True) -> list[dict[str, Any]]:
        q = """
            SELECT r.*, (SELECT count(*) FROM files f WHERE f.root_id=r.id AND f.status='ok')
                   AS file_count
            FROM roots r
        """
        if enabled_only:
            q += " WHERE r.enabled=1"
        q += " ORDER BY r.id"
        return [dict(r) for r in self.conn().execute(q)]

    def set_root_state(self, root_id: int, *, online: bool, scanned: bool = False) -> None:
        c = self.conn()
        with c:
            if scanned:
                c.execute("UPDATE roots SET online=?, last_scan=? WHERE id=?",
                          (int(online), time.time(), root_id))
            else:
                c.execute("UPDATE roots SET online=? WHERE id=?", (int(online), root_id))

    # ------------------------------------------------------------------ scanning
    def existing_files(self, root_id: int) -> dict[str, sqlite3.Row]:
        rows = self.conn().execute(
            "SELECT id, rel_path, size, mtime_ns, quick_hash, status FROM files WHERE root_id=?",
            (root_id,),
        )
        return {r["rel_path"]: r for r in rows}

    def missing_by_hash(self, hashes: Iterable[str]) -> dict[str, int]:
        """quick_hash -> file_id for files currently marked missing (any root)."""
        hashes = list(set(hashes))
        out: dict[str, int] = {}
        c = self.conn()
        for i in range(0, len(hashes), 500):
            chunk = hashes[i:i + 500]
            q = (f"SELECT id, quick_hash FROM files WHERE status='missing' "
                 f"AND quick_hash IN ({','.join('?' * len(chunk))})")
            for r in c.execute(q, chunk):
                out.setdefault(r["quick_hash"], r["id"])
        return out

    def mark_missing(self, file_ids: Iterable[int]) -> int:
        ids = list(file_ids)
        c = self.conn()
        with c:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                c.execute(
                    f"UPDATE files SET status='missing' WHERE id IN ({','.join('?' * len(chunk))})",
                    chunk,
                )
        return len(ids)

    def move_file(self, file_id: int, root_id: int, rel_path: str, mtime_ns: int) -> None:
        """A renamed/moved file: keep its id (and so its embeddings), update location."""
        filename = Path(rel_path).name
        c = self.conn()
        with c:
            c.execute(
                "UPDATE files SET root_id=?, rel_path=?, filename=?, mtime_ns=?, status='ok', "
                "scanned_at=? WHERE id=?",
                (root_id, rel_path, filename, mtime_ns, time.time(), file_id),
            )
            c.execute("UPDATE files_fts SET filename=? WHERE rowid=?",
                      (_fts_filename(filename), file_id))

    def write_parsed(self, items: Sequence[ParsedFile]) -> None:
        """Insert or update a batch of scanned files in one transaction."""
        c = self.conn()
        now = time.time()
        with c:
            for it in items:
                filename = Path(it.rel_path).name
                m = it.meta
                tech = (
                    (m.container, m.codec, m.sr, m.channels, m.bits, m.frames, m.duration)
                    if m else (None,) * 7
                )
                status = "error" if it.error else "ok"
                if it.file_id is None:
                    cur = c.execute(
                        "INSERT INTO files(root_id, rel_path, filename, size, mtime_ns, quick_hash,"
                        " container, codec, sr, channels, bits, frames, duration, status, error,"
                        " scanned_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                        " ON CONFLICT(root_id, rel_path) DO UPDATE SET"
                        " size=excluded.size, mtime_ns=excluded.mtime_ns,"
                        " quick_hash=excluded.quick_hash, container=excluded.container,"
                        " codec=excluded.codec, sr=excluded.sr, channels=excluded.channels,"
                        " bits=excluded.bits, frames=excluded.frames, duration=excluded.duration,"
                        " status=excluded.status, error=excluded.error,"
                        " scanned_at=excluded.scanned_at RETURNING id",
                        (it.root_id, it.rel_path, filename, it.size, it.mtime_ns, it.quick_hash,
                         *tech, status, it.error, now),
                    )
                    file_id = cur.fetchone()[0]
                else:
                    file_id = it.file_id
                    c.execute(
                        "UPDATE files SET size=?, mtime_ns=?, quick_hash=?, container=?, codec=?,"
                        " sr=?, channels=?, bits=?, frames=?, duration=?, status=?, error=?,"
                        " scanned_at=? WHERE id=?",
                        (it.size, it.mtime_ns, it.quick_hash, *tech, status, it.error, now,
                         file_id),
                    )
                self._write_meta(c, file_id, filename, m, it.fields)

    def _write_meta(self, c: sqlite3.Connection, file_id: int, filename: str,
                    m: AudioMeta | None, fl: DescriptiveFields | None) -> None:
        c.execute("DELETE FROM meta WHERE file_id=?", (file_id,))
        c.execute("DELETE FROM files_fts WHERE rowid=?", (file_id,))
        fl = fl or DescriptiveFields(fx_name=Path(filename).stem)
        if m is not None:
            c.execute(
                "INSERT INTO meta(file_id, description, fx_name, keywords, library, manufacturer,"
                " ucs_catid, ucs_category, ucs_subcategory, ucs_source, user_category, creator_id,"
                " source_id, originator, originator_ref, origination_date, time_reference,"
                " coding_history, ixml, tags) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (file_id, fl.description, fl.fx_name, fl.keywords, fl.library, fl.manufacturer,
                 fl.ucs_catid, fl.ucs_category, fl.ucs_subcategory, fl.ucs_source,
                 fl.user_category, fl.creator_id, fl.source_id,
                 m.originator, m.originator_ref, m.origination_date, m.time_reference,
                 m.coding_history, json.dumps(m.ixml) if m.ixml else None,
                 json.dumps(m.tags) if m.tags else None),
            )
        ucs_text = " ".join(filter(None, [
            fl.ucs_catid, _split_camel(fl.ucs_catid), fl.ucs_category, fl.ucs_subcategory,
            fl.user_category,
        ]))
        c.execute(
            "INSERT INTO files_fts(rowid, filename, description, fx_name, ucs, keywords, library)"
            " VALUES (?,?,?,?,?,?,?)",
            (file_id, _fts_filename(filename), fl.description, fl.fx_name, ucs_text,
             fl.keywords, " ".join(filter(None, [fl.library, fl.manufacturer]))),
        )

    # ------------------------------------------------------------------ queries
    def _filter_sql(self, filters: dict[str, Any] | None,
                    include_unavailable: bool = False) -> tuple[str, list[Any]]:
        # include_unavailable: playlists keep showing missing files and files on
        # disabled roots (greyed out), the way a music app keeps unavailable tracks.
        where = [] if include_unavailable else ["f.status='ok'", "r.enabled=1"]
        params: list[Any] = []
        f = filters or {}
        if f.get("playlist_id") is not None:
            where.append("f.id IN (SELECT file_id FROM playlist_items WHERE playlist_id=?)")
            params.append(int(f["playlist_id"]))
        if f.get("catids"):
            ids = list(f["catids"])
            where.append(f"m.ucs_catid IN ({','.join('?' * len(ids))})")
            params += ids
        if f.get("category"):
            where.append("m.ucs_category=?")
            params.append(f["category"])
        if f.get("library"):
            where.append("m.library=?")
            params.append(f["library"])
        if f.get("root_ids"):
            ids = [int(x) for x in f["root_ids"]]
            where.append(f"f.root_id IN ({','.join('?' * len(ids))})")
            params += ids
        if f.get("min_duration") is not None:
            where.append("f.duration>=?")
            params.append(float(f["min_duration"]))
        if f.get("max_duration") is not None:
            where.append("f.duration<=?")
            params.append(float(f["max_duration"]))
        if f.get("min_sr"):
            where.append("f.sr>=?")
            params.append(int(f["min_sr"]))
        ch = f.get("channels")
        if ch == "mono":
            where.append("f.channels=1")
        elif ch == "stereo":
            where.append("f.channels=2")
        elif ch == "multi":
            where.append("f.channels>2")
        if f.get("online_only"):
            where.append("r.online=1")
        return " AND ".join(where) or "1", params

    def has_filters(self, filters: dict[str, Any] | None) -> bool:
        return bool(self._filter_sql(filters)[1]) or bool(
            filters and (filters.get("channels") or filters.get("online_only"))
        )

    def filtered_ids(self, filters: dict[str, Any] | None) -> list[int]:
        where, params = self._filter_sql(filters)
        q = (f"SELECT f.id FROM files f JOIN roots r ON r.id=f.root_id "
             f"LEFT JOIN meta m ON m.file_id=f.id WHERE {where}")
        return [r[0] for r in self.conn().execute(q, params)]

    def search_fts(self, text: str, filters: dict[str, Any] | None,
                   limit: int = 200) -> list[tuple[int, float]]:
        """(file_id, score) best-first. Empty text = browse by filename."""
        where, params = self._filter_sql(filters)
        tokens = fts_tokens(text)
        c = self.conn()
        if not tokens:
            q = (f"SELECT f.id FROM files f JOIN roots r ON r.id=f.root_id "
                 f"LEFT JOIN meta m ON m.file_id=f.id WHERE {where} "
                 f"ORDER BY f.filename COLLATE NOCASE LIMIT ?")
            return [(r[0], 0.0) for r in c.execute(q, [*params, limit])]
        # Every token must match (implicit AND), each as a prefix. If that
        # finds too little, add OR matches after it, still bm25-ranked so files
        # matching more words come first. Why: an all-words AND dies on any
        # word the library never uses. On BOOM ONE, "footstep on wet pavement"
        # matched nothing ("pavement" appears nowhere), and hybrid then fell
        # back to pure CLAP, which ranked "Goat Chew" first.
        terms = _query_terms(tokens)
        out = self._fts_run(" ".join(terms), where, params, limit)
        if len(out) < min(limit, 20) and len(terms) > 1:
            seen = {fid for fid, _ in out}
            for fid, sc in self._fts_run(" OR ".join(terms), where, params, limit):
                if fid not in seen and len(out) < limit:
                    out.append((fid, sc - 1000.0))       # always below the AND matches
        return out

    def _fts_run(self, match: str, where: str, params: list, limit: int) -> list[tuple[int, float]]:
        q = (f"SELECT f.id, bm25(files_fts, 2.0, 3.0, 3.0, 2.0, 1.0, 0.5) AS score "
             f"FROM files_fts JOIN files f ON f.id=files_fts.rowid "
             f"JOIN roots r ON r.id=f.root_id LEFT JOIN meta m ON m.file_id=f.id "
             f"WHERE files_fts MATCH ? AND {where} ORDER BY score LIMIT ?")
        # bm25 is lower-is-better; negate so callers see higher-is-better.
        return [(r[0], -r[1]) for r in self.conn().execute(q, [match, *params, limit])]

    def suggest_ucs(self, text: str, limit: int = 8) -> list[dict[str, str]]:
        """UCS categories whose names/synonyms match any query token."""
        tokens = fts_tokens(text)
        if not tokens:
            return []
        match = " OR ".join('"' + t.replace('"', '""') + '"*' for t in tokens)
        rows = self.conn().execute(
            "SELECT catid, category, subcategory FROM ucs_fts WHERE ucs_fts MATCH ? "
            "ORDER BY bm25(ucs_fts, 0, 3.0, 3.0, 1.0, 1.5) LIMIT ?",
            (match, limit),
        )
        return [dict(r) for r in rows]

    def get_files(self, ids: Sequence[int]) -> list[dict[str, Any]]:
        """Hydrate result rows, preserving the order of ``ids``."""
        if not ids:
            return []
        c = self.conn()
        rows: dict[int, dict[str, Any]] = {}
        for i in range(0, len(ids), 500):
            chunk = list(ids[i:i + 500])
            q = (f"SELECT {_LIST_COLS} FROM files f JOIN roots r ON r.id=f.root_id "
                 f"LEFT JOIN meta m ON m.file_id=f.id "
                 f"WHERE f.id IN ({','.join('?' * len(chunk))})")
            for r in c.execute(q, chunk):
                rows[r["id"]] = dict(r)
        return [rows[i] for i in ids if i in rows]

    def get_file_detail(self, file_id: int) -> dict[str, Any] | None:
        r = self.conn().execute(
            f"SELECT {_LIST_COLS}, f.mtime_ns, f.error, f.scanned_at, m.originator,"
            f" m.originator_ref, m.origination_date, m.time_reference, m.coding_history,"
            f" m.ixml, m.tags FROM files f JOIN roots r ON r.id=f.root_id"
            f" LEFT JOIN meta m ON m.file_id=f.id WHERE f.id=?",
            (file_id,),
        ).fetchone()
        if r is None:
            return None
        d = dict(r)
        for k in ("ixml", "tags"):
            d[k] = json.loads(d[k]) if d.get(k) else {}
        return d

    def file_path(self, file_id: int) -> tuple[Path, dict[str, Any]] | None:
        r = self.conn().execute(
            "SELECT f.rel_path, f.quick_hash, f.container, f.codec, f.sr, f.channels, f.frames,"
            " r.path AS root_path, r.online FROM files f JOIN roots r ON r.id=f.root_id"
            " WHERE f.id=?",
            (file_id,),
        ).fetchone()
        if r is None:
            return None
        return Path(r["root_path"]) / r["rel_path"], dict(r)

    def ucs_tree(self) -> list[dict[str, Any]]:
        rows = self.conn().execute(
            "SELECT m.ucs_category AS category, m.ucs_subcategory AS subcategory,"
            " m.ucs_catid AS catid, count(*) AS n"
            " FROM files f JOIN roots r ON r.id=f.root_id JOIN meta m ON m.file_id=f.id"
            " WHERE f.status='ok' AND r.enabled=1 AND m.ucs_category IS NOT NULL"
            " AND m.ucs_category != ''"
            " GROUP BY m.ucs_category, m.ucs_subcategory, m.ucs_catid"
            " ORDER BY m.ucs_category, m.ucs_subcategory"
        )
        tree: dict[str, dict[str, Any]] = {}
        for r in rows:
            node = tree.setdefault(r["category"], {"category": r["category"], "n": 0, "subs": []})
            node["n"] += r["n"]
            node["subs"].append({"subcategory": r["subcategory"], "catid": r["catid"], "n": r["n"]})
        return list(tree.values())

    def libraries(self) -> list[dict[str, Any]]:
        rows = self.conn().execute(
            "SELECT m.library AS library, count(*) AS n FROM files f"
            " JOIN roots r ON r.id=f.root_id JOIN meta m ON m.file_id=f.id"
            " WHERE f.status='ok' AND r.enabled=1 AND m.library IS NOT NULL AND m.library != ''"
            " GROUP BY m.library ORDER BY n DESC LIMIT 500"
        )
        return [dict(r) for r in rows]

    def stats(self, model_id: str | None = None) -> dict[str, Any]:
        c = self.conn()
        counts = {r["status"]: r["n"] for r in c.execute(
            "SELECT f.status, count(*) AS n FROM files f JOIN roots r ON r.id=f.root_id"
            " WHERE r.enabled=1 GROUP BY f.status")}
        out: dict[str, Any] = {
            "files": counts.get("ok", 0),
            "missing": counts.get("missing", 0),
            "errors": counts.get("error", 0),
            "ucs_tagged": c.execute(
                "SELECT count(*) FROM meta m JOIN files f ON f.id=m.file_id"
                " JOIN roots r ON r.id=f.root_id WHERE f.status='ok' AND r.enabled=1"
                " AND m.ucs_catid IS NOT NULL AND m.ucs_catid != ''").fetchone()[0],
            "total_duration": c.execute(
                "SELECT coalesce(sum(f.duration),0) FROM files f JOIN roots r ON r.id=f.root_id"
                " WHERE f.status='ok' AND r.enabled=1").fetchone()[0],
        }
        if model_id:
            out["embedded"] = c.execute(
                "SELECT count(*) FROM embed_state s JOIN files f ON f.id=s.file_id"
                " JOIN roots r ON r.id=f.root_id WHERE s.model_id=? AND s.status='ok'"
                " AND s.quick_hash=f.quick_hash AND f.status='ok' AND r.enabled=1",
                (model_id,)).fetchone()[0]
            out["embed_errors"] = c.execute(
                "SELECT count(*) FROM embed_state s JOIN files f ON f.id=s.file_id"
                " WHERE s.model_id=? AND s.status='error' AND s.quick_hash=f.quick_hash",
                (model_id,)).fetchone()[0]
        return out

    # ------------------------------------------------------------------ embeddings
    def pending_embed(self, model_id: str, retry_errors: bool = False) -> list[sqlite3.Row]:
        """Files with no current embedding for this model (on online roots only)."""
        cond = "s.file_id IS NULL OR s.quick_hash IS NOT f.quick_hash"
        if retry_errors:
            cond += " OR s.status='error'"
        q = (
            "SELECT f.id, f.rel_path, f.quick_hash, f.duration, r.path AS root_path"
            " FROM files f JOIN roots r ON r.id=f.root_id"
            " LEFT JOIN embed_state s ON s.file_id=f.id AND s.model_id=?"
            f" WHERE f.status='ok' AND r.enabled=1 AND r.online=1 AND ({cond})"
            " ORDER BY f.root_id, f.rel_path"
        )
        return list(self.conn().execute(q, (model_id,)))

    def record_embeddings(
        self,
        model_id: str,
        shard: tuple[str, int, int] | None,
        done: Sequence[tuple[int, str, Sequence[tuple[int, float, int]]]],
        errors: Sequence[tuple[int, str, str]],
    ) -> int | None:
        """Register a written shard and the windows it holds.

        shard: (path, rows, dim) of an .npy already on disk, or None when the
        batch is errors only. done: (file_id, quick_hash, [(window_idx,
        t_start, shard_row), ...]). errors: (file_id, quick_hash, message).
        One transaction: a crash leaves the whole shard recorded or none of it
        (an unrecorded .npy is an orphan, ignored by the vector store).
        """
        c = self.conn()
        now = time.time()
        shard_id: int | None = None
        with c:
            if shard is not None:
                cur = c.execute(
                    "INSERT INTO embed_shards(model_id, path, rows, dim, created)"
                    " VALUES (?,?,?,?,?)",
                    (model_id, shard[0], shard[1], shard[2], now),
                )
                shard_id = int(cur.lastrowid)
            for file_id, qh, windows in done:
                c.execute("DELETE FROM embeddings WHERE file_id=? AND model_id=?",
                          (file_id, model_id))
                c.executemany(
                    "INSERT INTO embeddings(file_id, model_id, window_idx, t_start, shard_id, row)"
                    " VALUES (?,?,?,?,?,?)",
                    [(file_id, model_id, w, t, shard_id, row) for (w, t, row) in windows],
                )
                c.execute(
                    "INSERT OR REPLACE INTO embed_state(file_id, model_id, quick_hash, n_windows,"
                    " status, error, updated) VALUES (?,?,?,?, 'ok', NULL, ?)",
                    (file_id, model_id, qh, len(windows), now),
                )
            for file_id, qh, msg in errors:
                c.execute(
                    "INSERT OR REPLACE INTO embed_state(file_id, model_id, quick_hash, n_windows,"
                    " status, error, updated) VALUES (?,?,?,0,'error',?,?)",
                    (file_id, model_id, qh, msg[:500], now),
                )
        return shard_id

    def vector_rows(self, model_id: str) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
        """(shards, rows) for every currently-valid embedding window of this model."""
        c = self.conn()
        shards = list(c.execute(
            "SELECT id, path, rows, dim FROM embed_shards WHERE model_id=? ORDER BY id",
            (model_id,)))
        rows = list(c.execute(
            "SELECT e.shard_id, e.row, e.file_id, e.window_idx, e.t_start"
            " FROM embeddings e"
            " JOIN embed_state s ON s.file_id=e.file_id AND s.model_id=e.model_id"
            " JOIN files f ON f.id=e.file_id JOIN roots r ON r.id=f.root_id"
            " WHERE e.model_id=? AND s.status='ok' AND s.quick_hash=f.quick_hash"
            " AND f.status='ok' AND r.enabled=1"
            " ORDER BY e.shard_id, e.row",
            (model_id,)))
        return shards, rows


_STOPWORDS = frozenset(
    ["a", "an", "and", "at", "by", "for", "from", "in", "into", "of", "off", "on", "onto", "or", "over", "the", "then", "through", "to", "under", "up", "with", "without", "sound", "sounds", "noise"])


def _query_terms(tokens: list[str]) -> list[str]:
    """FTS prefix terms: stopwords dropped (unless that leaves nothing), plurals trimmed.

    "footsteps*" would miss "footstep", while "footstep*" matches both.
    """
    kept = [t for t in tokens if t.lower() not in _STOPWORDS] or tokens
    out = []
    for t in kept:
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        out.append('"' + t.replace('"', '""') + '"*')
    return out


def _fts_filename(name: str) -> str:
    stem = Path(name).stem
    return re.sub(r"[_\-.]+", " ", stem) + " " + _split_camel(stem.split("_")[0])
