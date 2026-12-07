"""Export: copy original library files out to a folder the user picks.

The copy is byte-for-byte (``shutil.copy2``, so mtimes survive): metadata
chunks (BEXT/iXML/UCS names) travel with the file, which is the point of
exporting rather than re-rendering. Files are addressed by catalog id; the
only client-supplied path is the *destination* folder.

Each file is written to ``.<name>.dammit-part`` and renamed into place, so a
cancel, a full disk or a dropped share never leaves a truncated ``.wav`` that
looks finished, and ``overwrite`` replaces the old file atomically.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from dammit.core.index.catalog import Catalog
from dammit.core.task import TaskContext

CONFLICTS = ("rename", "skip", "overwrite")
LAYOUTS = ("flat", "folders")      # folders = keep each file's path under its root
PART_SUFFIX = ".dammit-part"
LIST_MAX_FILES = 200               # names returned in the job outputs, for the UI


class ExportError(ValueError):
    pass


def clean_subfolder(name: str | None) -> str:
    """One folder name, never a path: no separators, no ``..``, no leading dot."""
    name = (name or "").strip().replace("/", "-").replace("\\", "-").strip(". ")
    return name[:120]


def resolve_dest(dest: str, subfolder: str | None = None) -> Path:
    raw = (dest or "").strip()
    if not raw:
        raise ExportError("choose a destination folder")
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        raise ExportError("destination must be an absolute path")
    p = Path(os.path.abspath(p))
    if p.exists() and not p.is_dir():
        raise ExportError(f"{p} is a file, not a folder")
    sub = clean_subfolder(subfolder)
    return p / sub if sub else p


def _free_name(target: Path, taken: set[Path]) -> Path:
    """``name.wav`` → ``name (2).wav``, ``name (3).wav``… first one not on disk or taken."""
    n = 2
    while True:
        cand = target.with_name(f"{target.stem} ({n}){target.suffix}")
        if cand not in taken and not cand.exists():
            return cand
        n += 1


def export_files(catalog: Catalog, file_ids: Iterable[int], dest: Path, ctx: TaskContext,
                 *, layout: str = "flat", conflict: str = "rename",
                 library_roots: Iterable[str] = ()) -> dict[str, Any]:
    if layout not in LAYOUTS:
        raise ExportError(f"layout must be one of {', '.join(LAYOUTS)}")
    if conflict not in CONFLICTS:
        raise ExportError(f"conflict must be one of {', '.join(CONFLICTS)}")
    ids = list(dict.fromkeys(int(i) for i in file_ids))      # dedupe, keep order
    if not ids:
        raise ExportError("nothing to export")

    dest = Path(dest)
    for root in library_roots:
        if dest == Path(root) or Path(root) in dest.parents:
            # Not refused (it may be deliberate), but the next scan will index the copies.
            ctx.log(f"Destination is inside library root {root}: the copies will be "
                    "scanned as new files", "warning")
    dest.mkdir(parents=True, exist_ok=True)
    if not os.access(dest, os.W_OK):
        raise ExportError(f"{dest} is not writable")

    stats = {"copied": 0, "skipped": 0, "missing": 0, "failed": 0, "bytes": 0}
    written: list[str] = []
    # Names this run has already produced. Two sources with the same filename
    # (flat layout, or two roots) must never overwrite *each other*, whatever
    # the conflict mode says about files that were there before.
    taken: set[Path] = set()
    total = len(ids)
    ctx.log(f"Exporting {total} file{'s' * (total != 1)} to {dest}")
    ctx.progress(0, total, "copying")

    for i, fid in enumerate(ids):
        ctx.check_cancel()
        res = catalog.file_path(fid)
        if res is None:
            stats["missing"] += 1
            ctx.log(f"#{fid}: not in the catalog", "warning")
            ctx.progress(i + 1, total)
            continue
        src, info = res
        if not src.is_file():
            stats["missing"] += 1
            ctx.log(f"{info['rel_path']}: offline or missing, skipped", "warning")
            ctx.progress(i + 1, total)
            continue

        rel = Path(info["rel_path"]) if layout == "folders" else Path(src.name)
        target = dest / rel
        # rel_path comes from our own scanner, but never write outside dest.
        if dest not in target.parents:
            stats["failed"] += 1
            ctx.log(f"{info['rel_path']}: refusing a path outside the destination", "error")
            ctx.progress(i + 1, total)
            continue

        if target in taken:
            target = _free_name(target, taken)
        elif target.exists():
            if conflict == "skip":
                stats["skipped"] += 1
                taken.add(target)
                ctx.progress(i + 1, total)
                continue
            if conflict == "rename":
                target = _free_name(target, taken)

        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f".{target.name}{PART_SUFFIX}")
        try:
            shutil.copy2(src, part)
            os.replace(part, target)
        except OSError as e:
            part.unlink(missing_ok=True)
            stats["failed"] += 1
            ctx.log(f"{info['rel_path']}: {e}", "error")
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        else:
            taken.add(target)
            stats["copied"] += 1
            stats["bytes"] += target.stat().st_size
            if len(written) < LIST_MAX_FILES:
                written.append(target.relative_to(dest).as_posix())
        ctx.progress(i + 1, total)

    level = "success" if not (stats["failed"] or stats["missing"]) else "warning"
    ctx.log(f"Copied {stats['copied']}, skipped {stats['skipped']}, "
            f"missing {stats['missing']}, failed {stats['failed']} → {dest}", level)
    return {"dest": str(dest), "total": total, "files": written, **stats}


def list_dirs(path: str | None, *, hidden: bool = False) -> dict[str, Any]:
    """Sub-folders of ``path`` (home when empty) for the destination picker.

    Names only — no files, no contents. A path that doesn't exist yet walks up
    to its nearest existing parent, so a half-typed path still lands somewhere.
    """
    p = Path(os.path.expanduser((path or "").strip() or "~"))
    if not p.is_absolute():
        raise ExportError("path must be absolute")
    p = Path(os.path.abspath(p))
    while not p.is_dir() and p != p.parent:
        p = p.parent
    dirs = []
    try:
        with os.scandir(p) as it:
            for e in it:
                if not hidden and e.name.startswith("."):
                    continue
                try:
                    if e.is_dir():
                        dirs.append(e.name)
                except OSError:
                    continue
    except PermissionError as e:
        raise ExportError(f"cannot read {p}") from e
    dirs.sort(key=str.lower)
    return {
        "path": str(p),
        "parent": str(p.parent) if p != p.parent else None,
        "dirs": dirs,
        "writable": os.access(p, os.W_OK),
        "home": str(Path.home()),
    }

