"""Incremental library scanner.

Per root:
  1. Walk the tree, collecting (rel_path, size, mtime_ns) for audio files.
  2. Diff against the catalog:
       unchanged  size+mtime equal              -> nothing (no file I/O)
       changed    size or mtime differ          -> re-parse
       restored   was 'missing', back unchanged -> flip to ok
       vanished   in catalog, not on disk       -> mark 'missing'
       new        not in catalog                -> quick_hash, then either
                  a move (hash matches a missing file: keep its id, and so
                  its embeddings) or a fresh parse
  3. Parse metadata on a thread pool (I/O-bound) and write in batches.

A second scan of an unchanged library touches only directory entries, so it
is a cheap way to pick up new purchases.

Offline handling: a root path that doesn't exist, or exists but is empty
while the catalog holds files for it (an unmounted mount point), is marked
offline and left alone. Nothing is marked missing for an offline root.
"""

from __future__ import annotations

import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dammit.core.index.catalog import Catalog, ParsedFile
from dammit.core.index.fields import derive_fields
from dammit.core.index.metadata import read_metadata
from dammit.core.index.ucs import UcsTable
from dammit.core.task import TaskContext

WRITE_BATCH = 500


@dataclass
class RootScanResult:
    root_id: int
    path: str
    online: bool
    seen: int = 0
    new: int = 0
    changed: int = 0
    moved: int = 0
    restored: int = 0
    missing: int = 0
    errors: int = 0
    seconds: float = 0.0
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class _Entry:
    rel: str
    size: int
    mtime_ns: int
    file_id: int | None = None
    quick_hash: str = field(default="")


def quick_hash(path: str | Path, size: int, nbytes: int = 65536) -> str:
    """Content fingerprint from size + first and last ``nbytes``.

    Cheap enough for NFS (two small reads) and stable across renames, which is
    all move detection needs. Not a dedupe-grade hash.
    """
    h = hashlib.blake2b(digest_size=16)
    h.update(size.to_bytes(8, "little"))
    with open(path, "rb") as f:
        h.update(f.read(nbytes))
        if size > 2 * nbytes:
            f.seek(size - nbytes)
            h.update(f.read(nbytes))
    return h.hexdigest()


def _walk(root: Path, exts: set[str], skip_hidden: bool, ctx: TaskContext,
          label: str) -> list[_Entry]:
    out: list[_Entry] = []
    stack = [root]
    last_report = time.monotonic()
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError as e:
            ctx.log(f"cannot read {d}: {e}", "warning")
            continue
        with it:
            for ent in it:
                name = ent.name
                # AppleDouble "._x.wav" files are resource forks left by macOS
                # copies; they have audio extensions but no audio.
                if name.startswith("._") or (skip_hidden and name.startswith(".")):
                    continue
                try:
                    if ent.is_dir(follow_symlinks=False):
                        stack.append(Path(ent.path))
                        continue
                    if not ent.is_file(follow_symlinks=True):
                        continue
                except OSError:
                    continue
                if os.path.splitext(name)[1].lower() not in exts:
                    continue
                try:
                    st = ent.stat(follow_symlinks=True)
                except OSError:
                    continue
                # Forward slashes on every OS: the catalog stays valid when a
                # library (and its index) is opened from Linux and Windows,
                # and rel paths compare equal across rescans from either.
                rel = Path(os.path.relpath(ent.path, root)).as_posix()
                out.append(_Entry(rel, st.st_size, st.st_mtime_ns))
        now = time.monotonic()
        if now - last_report > 1.0:
            ctx.check_cancel()
            ctx.progress(len(out), 0, f"walking {label}: {len(out):,} files")
            last_report = now
    return out


def scan_root(catalog: Catalog, root: dict[str, Any], cfg: dict[str, Any], ctx: TaskContext,
              ucs: UcsTable) -> RootScanResult:
    t0 = time.monotonic()
    root_id = int(root["id"])
    label = root.get("label") or root["path"]
    path = Path(root["path"])
    res = RootScanResult(root_id=root_id, path=str(path), online=False)
    icfg = cfg["index"]
    exts = {e.lower() for e in icfg["extensions"]}
    hash_bytes = int(icfg.get("quick_hash_bytes", 65536))
    workers = max(1, int(icfg.get("scan_workers", 8)))

    existing = catalog.existing_files(root_id)

    if not path.is_dir():
        catalog.set_root_state(root_id, online=False)
        res.note = "path not found — marked offline, catalog rows kept"
        ctx.log(f"[{label}] {res.note}", "warning")
        return res
    if existing and not any(os.scandir(path)):
        catalog.set_root_state(root_id, online=False)
        res.note = "directory is empty (unmounted?) — marked offline, catalog rows kept"
        ctx.log(f"[{label}] {res.note}", "warning")
        return res

    ctx.log(f"[{label}] walking {path}")
    entries = _walk(path, exts, bool(icfg.get("skip_hidden", True)), ctx, label)
    res.seen = len(entries)
    res.online = True
    ctx.log(f"[{label}] found {len(entries):,} audio files ({len(existing):,} in catalog)")

    seen_rel: set[str] = set()
    to_parse: list[_Entry] = []
    new_entries: list[_Entry] = []
    restored_ids: list[int] = []
    for e in entries:
        seen_rel.add(e.rel)
        row = existing.get(e.rel)
        if row is None:
            new_entries.append(e)
            continue
        same = row["size"] == e.size and row["mtime_ns"] == e.mtime_ns
        if same and row["status"] in ("ok", "error"):
            continue
        if same and row["status"] == "missing":
            restored_ids.append(row["id"])
            continue
        e.file_id = row["id"]
        to_parse.append(e)
    res.changed = len(to_parse)

    if restored_ids:
        c = catalog.conn()
        with c:
            c.executemany("UPDATE files SET status='ok' WHERE id=?", [(i,) for i in restored_ids])
        res.restored = len(restored_ids)

    vanished = [r["id"] for rel, r in existing.items()
                if rel not in seen_rel and r["status"] != "missing"]
    # Mark vanished first so move detection below can match against them.
    res.missing = catalog.mark_missing(vanished)

    # Fingerprint new files, then look for moves.
    if new_entries:
        ctx.set_phase(f"{label}: fingerprinting {len(new_entries):,} new files")

        def _hash(e: _Entry) -> _Entry:
            try:
                e.quick_hash = quick_hash(path / e.rel, e.size, hash_bytes)
            except OSError:
                e.quick_hash = ""
            return e

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, _ in enumerate(pool.map(_hash, new_entries), 1):
                if i % 200 == 0:
                    ctx.check_cancel()
                    ctx.progress(i, len(new_entries), f"{label}: fingerprinting")
        moves = catalog.missing_by_hash(e.quick_hash for e in new_entries if e.quick_hash)
        moved_ids: set[int] = set()
        for e in new_entries:
            fid = moves.pop(e.quick_hash, None) if e.quick_hash else None
            if fid is not None:
                catalog.move_file(fid, root_id, e.rel, e.mtime_ns)
                moved_ids.add(fid)
                res.moved += 1
            else:
                to_parse.append(e)
        res.new = len(new_entries) - res.moved
        # Only files that vanished from this root and didn't turn up elsewhere.
        res.missing = len(set(vanished) - moved_ids)

    # Parse metadata.
    if to_parse:
        total = len(to_parse)
        ctx.log(f"[{label}] parsing {total:,} files ({res.new:,} new, {res.changed:,} changed)")

        def _parse(e: _Entry) -> ParsedFile:
            abs_path = path / e.rel
            try:
                qh = e.quick_hash or quick_hash(abs_path, e.size, hash_bytes)
            except OSError as ex:
                return ParsedFile(root_id, e.rel, e.size, e.mtime_ns, "", None, None,
                                  error=f"read failed: {ex}", file_id=e.file_id)
            try:
                meta = read_metadata(abs_path)
                fields = derive_fields(meta, e.rel, ucs)
                return ParsedFile(root_id, e.rel, e.size, e.mtime_ns, qh, meta, fields,
                                  file_id=e.file_id)
            except Exception as ex:  # noqa: BLE001 - one bad file must not stop a scan
                return ParsedFile(root_id, e.rel, e.size, e.mtime_ns, qh, None, None,
                                  error=f"{type(ex).__name__}: {ex}", file_id=e.file_id)

        batch: list[ParsedFile] = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, pf in enumerate(pool.map(_parse, to_parse), 1):
                if pf.error:
                    res.errors += 1
                    if res.errors <= 20:
                        ctx.log(f"[{label}] {pf.rel_path}: {pf.error}", "warning")
                batch.append(pf)
                if len(batch) >= WRITE_BATCH:
                    catalog.write_parsed(batch)
                    batch.clear()
                    ctx.check_cancel()
                if i % 50 == 0 or i == total:
                    ctx.progress(i, total, f"{label}: parsing metadata")
        if batch:
            catalog.write_parsed(batch)

    catalog.set_root_state(root_id, online=True, scanned=True)
    res.seconds = round(time.monotonic() - t0, 2)
    ctx.log(
        f"[{label}] done in {res.seconds:.1f}s — new {res.new:,}, changed {res.changed:,}, "
        f"moved {res.moved:,}, restored {res.restored:,}, missing {res.missing:,}, "
        f"errors {res.errors:,}",
        "success",
    )
    return res


def scan_library(catalog: Catalog, cfg: dict[str, Any], ctx: TaskContext, ucs: UcsTable,
                 root_ids: list[int] | None = None) -> list[RootScanResult]:
    roots = catalog.sync_roots(cfg["library_roots"])
    if root_ids:
        roots = [r for r in roots if r["id"] in set(root_ids)]
    if not roots:
        ctx.log("No library roots configured. Add one in the Library tab.", "warning")
        return []
    results = []
    for r in roots:
        ctx.check_cancel()
        results.append(scan_root(catalog, r, cfg, ctx, ucs))
    return results
