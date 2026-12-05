"""Export: copy library files to a folder; conflict modes, layouts, routes."""

from __future__ import annotations

import pytest

from dammit.core.index.export import (
    ExportError,
    clean_subfolder,
    export_files,
    list_dirs,
    resolve_dest,
)
from dammit.core.index.scanner import scan_library
from dammit.core.task import TaskContext

from .test_server import _wait, client  # noqa: F401 - fixture


@pytest.fixture
def scanned(catalog, cfg, ucs, library):
    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    catalog.sync_roots(cfg["library_roots"])
    scan_library(catalog, cfg, TaskContext(), ucs)
    rows = catalog.conn().execute("SELECT id, filename, rel_path FROM files").fetchall()
    return {r["filename"].split("_")[0]: (r["id"], r["rel_path"]) for r in rows}


def test_flat_copy_is_byte_identical(catalog, library, scanned, tmp_path):
    dest = tmp_path / "out"
    ids = [scanned["DOORWood"][0], scanned["GUNPis"][0], scanned["DOORWood"][0]]
    r = export_files(catalog, ids, dest, TaskContext())
    assert (r["copied"], r["total"]) == (2, 2)                 # duplicate id dropped
    for key in ("DOORWood", "GUNPis"):
        rel = scanned[key][1]
        name = rel.split("/")[-1]
        assert (dest / name).read_bytes() == (library / rel).read_bytes()
    assert not list(dest.glob(".*dammit-part"))


def test_conflict_modes(catalog, scanned, tmp_path):
    dest = tmp_path / "out"
    fid, rel = scanned["DOORMetl"]
    name = rel.split("/")[-1]
    dest.mkdir()
    (dest / name).write_bytes(b"old")

    assert export_files(catalog, [fid], dest, TaskContext(), conflict="skip")["skipped"] == 1
    assert (dest / name).read_bytes() == b"old"

    r = export_files(catalog, [fid], dest, TaskContext(), conflict="rename")
    stem, ext = name.rsplit(".", 1)
    assert r["files"] == [f"{stem} (2).{ext}"]
    assert (dest / name).read_bytes() == b"old"

    export_files(catalog, [fid], dest, TaskContext(), conflict="overwrite")
    assert (dest / name).read_bytes() != b"old"


def test_folders_layout_keeps_rel_paths(catalog, scanned, tmp_path):
    dest = tmp_path / "out"
    ids = [v[0] for v in scanned.values()]
    r = export_files(catalog, ids, dest, TaskContext(), layout="folders")
    assert sorted(r["files"]) == sorted(v[1] for v in scanned.values())


def test_same_name_in_one_run_never_overwrites(catalog, cfg, ucs, library, tmp_path):
    # A second root with the same relative layout: flat export must keep both.
    from .conftest import write_wav
    other = tmp_path / "Other"
    write_wav(other / "Doors" / "DOORWood_Heavy Oak Slam Close_B00M_DOORS.wav", freq=400.0)
    cfg["library_roots"] = [{"path": str(library), "label": "A"}, {"path": str(other), "label": "B"}]
    catalog.sync_roots(cfg["library_roots"])
    scan_library(catalog, cfg, TaskContext(), ucs)
    ids = [r["id"] for r in catalog.conn().execute(
        "SELECT id FROM files WHERE filename LIKE 'DOORWood%'")]
    assert len(ids) == 2
    r = export_files(catalog, ids, tmp_path / "out", TaskContext(), conflict="overwrite")
    assert r["copied"] == 2 and len(set(r["files"])) == 2


def test_missing_files_are_reported_not_fatal(catalog, library, scanned, tmp_path):
    fid, rel = scanned["GUNPis"]
    (library / rel).unlink()
    r = export_files(catalog, [fid, scanned["DOORWood"][0], 999999], tmp_path / "out", TaskContext())
    assert (r["copied"], r["missing"]) == (1, 2)


def test_cancel_leaves_no_partial_files(catalog, scanned, tmp_path):
    class Cancel(TaskContext):
        n = 0

        def cancelled(self):
            self.n += 1
            return self.n > 1

    from dammit.core.task import JobCancelled
    dest = tmp_path / "out"
    with pytest.raises(JobCancelled):
        export_files(catalog, [v[0] for v in scanned.values()], dest, Cancel())
    assert len(list(dest.iterdir())) == 1


def test_dest_validation(tmp_path):
    assert clean_subfolder("  ../a/b  ") == "-a-b"
    assert clean_subfolder("..") == ""
    assert resolve_dest(str(tmp_path), "Door hits") == tmp_path / "Door hits"
    with pytest.raises(ExportError):
        resolve_dest("relative/path")
    with pytest.raises(ExportError):
        resolve_dest("")
    f = tmp_path / "file.txt"
    f.write_text("x")
    with pytest.raises(ExportError):
        resolve_dest(str(f))


def test_list_dirs(tmp_path):
    (tmp_path / "b").mkdir()
    (tmp_path / "A").mkdir()
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "file.wav").write_bytes(b"")
    d = list_dirs(str(tmp_path))
    assert d["dirs"] == ["A", "b"] and d["parent"] == str(tmp_path.parent) and d["writable"]
    assert ".hidden" in list_dirs(str(tmp_path), hidden=True)["dirs"]
    # A path that doesn't exist yet lands on its nearest existing parent.
    assert list_dirs(str(tmp_path / "nope" / "deeper"))["path"] == str(tmp_path)


def test_export_routes(client, tmp_path):  # noqa: F811
    client.post("/api/library/roots", json={"path": str(client.library_root)})
    assert _wait(client, client.post("/api/library/scan", json={}).json()["job_id"])[
        "status"] == "complete"
    files = client.post("/api/library/search", json={"text": "", "mode": "metadata"}).json()
    ids = [f["id"] for f in files["results"]]
    p = client.post("/api/library/playlists", json={"name": "Picks", "file_ids": ids[:3]}).json()

    dest = tmp_path / "exports"
    r = client.post("/api/library/export", json={"playlist_id": p["id"], "dest": str(dest),
                                                 "subfolder": "Picks"})
    assert r.status_code == 200, r.text
    rec = _wait(client, r.json()["job_id"])
    assert rec["status"] == "complete", rec
    assert rec["outputs"]["copied"] == 3
    assert len(list((dest / "Picks").iterdir())) == 3

    r = client.post("/api/library/export", json={"file_ids": ids[:1], "dest": str(dest)})
    assert _wait(client, r.json()["job_id"])["outputs"]["copied"] == 1

    assert client.post("/api/library/export", json={"file_ids": [], "dest": str(dest)}).status_code == 400
    assert client.post("/api/library/export", json={"file_ids": ids, "dest": "rel"}).status_code == 400
    assert client.post("/api/library/export", json={"file_ids": ids, "dest": str(dest),
                                                    "conflict": "nuke"}).status_code == 400
    assert client.post("/api/library/export", json={"playlist_id": 99999,
                                                    "dest": str(dest)}).status_code == 404

    d = client.get("/api/fs/dirs", params={"path": str(dest)}).json()
    assert d["dirs"] == ["Picks"]
