from __future__ import annotations

import os
import shutil

import pytest

from dammit.core.index.scanner import scan_library
from dammit.core.task import JobCancelled, TaskContext

from .conftest import bext_chunk, write_wav


def _scan(catalog, cfg, ucs, root):
    cfg["library_roots"] = [{"path": str(root), "label": "BOOM"}]
    return scan_library(catalog, cfg, TaskContext(), ucs)[0]


def test_initial_scan(catalog, cfg, ucs, library):
    r = _scan(catalog, cfg, ucs, library)
    assert r.online
    assert (r.seen, r.new, r.errors) == (4, 4, 0)   # ._ file and .txt skipped
    s = catalog.stats()
    assert s["files"] == 4
    assert s["ucs_tagged"] == 4                     # 3 by filename + 1 by iXML pair
    roots = catalog.list_roots()
    assert roots[0]["online"] == 1 and roots[0]["file_count"] == 4


def test_rescan_is_noop(catalog, cfg, ucs, library):
    _scan(catalog, cfg, ucs, library)
    r = _scan(catalog, cfg, ucs, library)
    assert (r.new, r.changed, r.moved, r.missing, r.errors) == (0, 0, 0, 0, 0)


def test_modify_detected(catalog, cfg, ucs, library):
    _scan(catalog, cfg, ucs, library)
    p = library / "Doors" / "DOORMetl_Steel Hatch Clang_B00M_DOORS.wav"
    write_wav(p, freq=1200.0, seconds=0.75, bext=bext_chunk("Steel hatch, edited"))
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    r = _scan(catalog, cfg, ucs, library)
    assert r.changed == 1
    hits = catalog.search_fts("edited", None)
    assert len(hits) == 1


def test_rename_keeps_file_id(catalog, cfg, ucs, library):
    _scan(catalog, cfg, ucs, library)
    old = library / "Guns" / "GUNPis_9mm Single Shot Outdoor_B00M_GUNS.wav"
    (fid,) = [f for f, _ in catalog.search_fts("9mm", None)]
    new = library / "Weapons" / "GUNPis_9mm Shot Renamed_B00M_GUNS.wav"
    new.parent.mkdir()
    shutil.move(old, new)
    r = _scan(catalog, cfg, ucs, library)
    assert (r.moved, r.new, r.missing) == (1, 0, 0)
    detail = catalog.get_file_detail(fid)
    assert detail["rel_path"] == "Weapons/GUNPis_9mm Shot Renamed_B00M_GUNS.wav"
    assert detail["status"] == "ok"
    # FTS filename updated with the move
    assert [f for f, _ in catalog.search_fts("Renamed", None)] == [fid]


def test_delete_marks_missing_and_restore(catalog, cfg, ucs, library, tmp_path):
    _scan(catalog, cfg, ucs, library)
    p = library / "Misc" / "rain_on_tin_roof_01.wav"
    stash = tmp_path / "stash.wav"
    shutil.move(p, stash)
    r = _scan(catalog, cfg, ucs, library)
    assert r.missing == 1
    assert catalog.stats()["files"] == 3
    assert catalog.stats()["missing"] == 1
    shutil.move(stash, p)
    r = _scan(catalog, cfg, ucs, library)
    assert r.restored == 1
    assert catalog.stats()["files"] == 4


def test_offline_root_keeps_rows(catalog, cfg, ucs, library, tmp_path):
    _scan(catalog, cfg, ucs, library)
    moved = tmp_path / "unplugged"
    shutil.move(library, moved)
    r = _scan(catalog, cfg, ucs, library)
    assert not r.online
    assert catalog.list_roots()[0]["online"] == 0
    assert catalog.stats()["files"] == 4              # nothing marked missing
    # Empty mount point (unmounted share) is also treated as offline.
    library.mkdir()
    r = _scan(catalog, cfg, ucs, library)
    assert not r.online
    assert catalog.stats()["files"] == 4


def test_removed_root_hidden_then_restored(catalog, cfg, ucs, library):
    _scan(catalog, cfg, ucs, library)
    catalog.sync_roots([])
    assert catalog.stats()["files"] == 0
    assert catalog.search_fts("door", None) == []
    catalog.sync_roots([{"path": str(library), "label": "BOOM"}])
    assert catalog.stats()["files"] == 4


def test_cancel(catalog, cfg, ucs, library):
    class Cancelled(TaskContext):
        def cancelled(self):
            return True

    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    with pytest.raises(JobCancelled):
        scan_library(catalog, cfg, Cancelled(), ucs)


def test_bad_file_recorded_not_fatal(catalog, cfg, ucs, library):
    (library / "Misc" / "broken.wav").write_bytes(b"RIFF\x10\x00\x00\x00WAVEjunkjunk")
    r = _scan(catalog, cfg, ucs, library)
    assert r.errors == 1
    s = catalog.stats()
    assert (s["files"], s["errors"]) == (4, 1)
