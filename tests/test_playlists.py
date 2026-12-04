"""Liked + playlists: core semantics and the HTTP routes."""

from __future__ import annotations

import pytest

from dammit.core.index.playlists import NotFound, PlaylistError, Playlists
from dammit.core.index.scanner import scan_library
from dammit.core.task import TaskContext

from .test_search import indexed  # noqa: F401 - fixture
from .test_server import _wait, client  # noqa: F401 - fixture


@pytest.fixture
def scanned(catalog, cfg, ucs, library):
    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    catalog.sync_roots(cfg["library_roots"])
    scan_library(catalog, cfg, TaskContext(), ucs)
    ids = {r["filename"].split("_")[0]: r["id"] for r in catalog.conn().execute(
        "SELECT id, filename FROM files")}
    return Playlists(catalog), ids


def _order(pl, pid, filters=None):
    return [r["id"] for r in pl.items(pid, filters)]


def test_liked_is_singleton_and_protected(catalog, scanned):
    pl, ids = scanned
    Playlists(catalog)                                   # re-open: still exactly one
    liked = [p for p in pl.list() if p["kind"] == "liked"]
    assert len(liked) == 1 and pl.list()[0]["kind"] == "liked"
    with pytest.raises(PlaylistError):
        pl.update(pl.liked_id, name="x")
    with pytest.raises(PlaylistError):
        pl.delete(pl.liked_id)
    with pytest.raises(PlaylistError):
        pl.move(pl.liked_id, ids["DOORWood"], None)


def test_add_is_a_set_and_keeps_order(scanned):
    pl, ids = scanned
    p = pl.create("  Door   hits ", file_ids=[ids["DOORWood"], ids["DOORMetl"]])
    assert p["name"] == "Door hits" and p["n"] == 2
    assert pl.add(p["id"], [ids["DOORWood"], ids["GUNPis"], ids["GUNPis"]]) == 1
    assert _order(pl, p["id"]) == [ids["DOORWood"], ids["DOORMetl"], ids["GUNPis"]]
    assert pl.get(p["id"])["duration"] == pytest.approx(1.5)

    pl.move(p["id"], ids["GUNPis"], ids["DOORWood"])
    assert _order(pl, p["id"]) == [ids["GUNPis"], ids["DOORWood"], ids["DOORMetl"]]
    pl.move(p["id"], ids["GUNPis"], None)
    assert _order(pl, p["id"]) == [ids["DOORWood"], ids["DOORMetl"], ids["GUNPis"]]

    assert pl.remove(p["id"], [ids["DOORMetl"]]) == 1
    assert _order(pl, p["id"]) == [ids["DOORWood"], ids["GUNPis"]]
    with pytest.raises(NotFound):
        pl.add(p["id"], [999999])
    with pytest.raises(PlaylistError):
        pl.create("   ")


def test_saved_match_time_and_liked_flag(catalog, scanned):
    pl, ids = scanned
    pl.add(pl.liked_id, [ids["rain"]], t=0.75)
    pl.add(pl.liked_id, [ids["GUNPis"]])
    rows = pl.items(pl.liked_id)
    assert [r["id"] for r in rows] == [ids["GUNPis"], ids["rain"]]   # newest first
    assert rows[1]["match_t"] == 0.75 and rows[0]["match_t"] is None
    flags = {r["id"]: r["liked"] for r in catalog.get_files(list(ids.values()))}
    assert flags[ids["rain"]] == 1 and flags[ids["DOORWood"]] == 0
    assert sorted(pl.memberships(ids["rain"])) == [pl.liked_id]


def test_search_within_playlist(catalog, scanned):
    pl, ids = scanned
    p = pl.create("Doors", file_ids=[ids["DOORWood"]])
    hits = [fid for fid, _ in catalog.search_fts("door", {"playlist_id": p["id"]})]
    assert hits == [ids["DOORWood"]]
    assert _order(pl, p["id"], {"channels": "stereo"}) == []


def test_semantic_search_within_playlist(indexed, catalog):  # noqa: F811
    searcher, _ = indexed
    pl = Playlists(catalog)
    gun = searcher.search("GUN", "metadata")["results"][0]["id"]
    p = pl.create("Guns", file_ids=[gun])
    res = searcher.search("3000", "semantic", {"playlist_id": p["id"]})
    assert [r["id"] for r in res["results"]] == [gun]


def test_playlists_follow_moves_and_keep_missing(catalog, cfg, ucs, library, scanned):
    pl, ids = scanned
    p = pl.create("Keep", file_ids=[ids["DOORWood"], ids["rain"]])
    src = next(library.glob("Doors/DOORWood_*.wav"))
    src.rename(library / "Misc" / src.name)               # moved: same file id
    (library / "Misc" / "rain_on_tin_roof_01.wav").unlink()  # gone: kept, marked missing
    scan_library(catalog, cfg, TaskContext(), ucs)
    rows = pl.items(p["id"])
    assert [r["id"] for r in rows] == [ids["DOORWood"], ids["rain"]]
    assert rows[0]["rel_path"].startswith("Misc/") and rows[0]["status"] == "ok"
    assert rows[1]["status"] == "missing"


def test_delete_drops_items(catalog, scanned):
    pl, ids = scanned
    p = pl.create("Temp", file_ids=[ids["DOORWood"]])
    pl.delete(p["id"])
    assert catalog.conn().execute("SELECT count(*) FROM playlist_items").fetchone()[0] == 0
    with pytest.raises(NotFound):
        pl.items(p["id"])


def test_playlist_routes(client):  # noqa: F811
    client.post("/api/library/roots", json={"path": str(client.library_root)})
    assert _wait(client, client.post("/api/library/scan", json={}).json()["job_id"])[
        "status"] == "complete"
    files = client.post("/api/library/search", json={"text": "", "mode": "metadata"}).json()
    ids = [r["id"] for r in files["results"]]
    assert all(r["liked"] == 0 for r in files["results"])

    lst = client.get("/api/library/playlists").json()
    liked = lst["liked_id"]
    assert client.post(f"/api/library/playlists/{liked}/add",
                       json={"file_ids": [ids[0]], "t": 0.2}).json()["added"] == 1
    assert client.get(f"/api/library/file/{ids[0]}").json()["liked"] == 1

    p = client.post("/api/library/playlists", json={"name": "Picks", "file_ids": ids[:3]}).json()
    assert p["n"] == 3
    assert client.post(f"/api/library/playlists/{p['id']}/move",
                       json={"file_id": ids[2], "before_id": ids[0]}).status_code == 200
    b = client.post(f"/api/library/playlists/{p['id']}/browse", json={}).json()
    assert [r["id"] for r in b["results"]] == [ids[2], ids[0], ids[1]]
    assert b["playlist"]["name"] == "Picks"

    s = client.post("/api/library/search", json={
        "text": "", "mode": "metadata", "filters": {"playlist_id": liked}}).json()
    assert [r["id"] for r in s["results"]] == [ids[0]]
    assert sorted(client.get(f"/api/library/file/{ids[0]}/playlists").json()[
        "playlist_ids"]) == sorted([liked, p["id"]])

    assert client.patch(f"/api/library/playlists/{p['id']}",
                        json={"name": "Best"}).json()["name"] == "Best"
    assert client.patch(f"/api/library/playlists/{liked}", json={"name": "x"}).status_code == 400
    assert client.delete(f"/api/library/playlists/{liked}").status_code == 400
    assert client.post(f"/api/library/playlists/{p['id']}/remove",
                       json={"file_ids": [ids[0]]}).json()["removed"] == 1
    assert client.delete(f"/api/library/playlists/{p['id']}").status_code == 200
    assert client.post("/api/library/playlists/9999/browse", json={}).status_code == 404
