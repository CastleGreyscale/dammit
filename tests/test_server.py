"""End-to-end through the FastAPI app (no GPU: only metadata search)."""

from __future__ import annotations

import importlib
import json
import sys
import time

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch, library):
    cfg_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    cfg_dir.mkdir()
    (cfg_dir / "defaults.json").write_text(json.dumps({
        "_comment": "test",
        "models_root": "",
        "index_dir": str(tmp_path / "index"),
        "library_roots": [],
    }))
    monkeypatch.setenv("DAMMIT_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("DAMMIT_DATA_DIR", str(data_dir))
    # paths / config / server read the env at import: import them fresh.
    for mod in [m for m in sys.modules if m.startswith("dammit.")]:
        del sys.modules[mod]
    server = importlib.import_module("dammit.ui.dammit_web_server")
    from fastapi.testclient import TestClient

    with TestClient(server.app) as c:
        c.library_root = library
        c.cfg_dir = cfg_dir
        c.server = server
        yield c
    server.library.catalog.close()
    for mod in [m for m in sys.modules if m.startswith("dammit.")]:
        del sys.modules[mod]


def _wait(client, job_id, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        rec = client.get(f"/api/status/{job_id}").json()
        if rec["status"] in ("complete", "failed", "cancelled"):
            return rec
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_full_flow(client):
    assert client.get("/health").json()["status"] == "ok"

    r = client.post("/api/library/roots", json={"path": str(client.library_root),
                                                "label": "BOOM"})
    assert r.status_code == 200 and r.json()["exists"]
    saved = json.loads((client.cfg_dir / "defaults.json").read_text())
    assert saved["library_roots"][0]["label"] == "BOOM"
    assert saved["_comment"] == "test"          # other keys preserved

    job = client.post("/api/library/scan", json={}).json()["job_id"]
    rec = _wait(client, job)
    assert rec["status"] == "complete", rec
    assert rec["outputs"]["roots"][0]["new"] == 4
    assert any("parsing" in line["line"] for line in rec["console_log"])

    status = client.get("/api/library/status").json()
    assert status["stats"]["files"] == 4
    assert status["roots"][0]["online"] == 1

    res = client.post("/api/library/search", json={"text": "oak", "mode": "hybrid"}).json()
    assert res["mode"] == "metadata" and res["notes"]   # no embeddings yet
    assert len(res["results"]) == 1
    fid = res["results"][0]["id"]

    d = client.get(f"/api/library/file/{fid}").json()
    assert d["ucs_catid"] == "DOORWood"
    assert d["ixml"]["USER.MANUFACTURER"] == "BOOM Library"
    assert d["playable"] is True

    a = client.get(f"/api/library/audio/{fid}")
    assert a.status_code == 200 and a.content[:4] == b"RIFF"
    ranged = client.get(f"/api/library/audio/{fid}", headers={"Range": "bytes=0-99"})
    assert ranged.status_code == 206 and len(ranged.content) == 100

    pk = client.get(f"/api/library/peaks/{fid}?buckets=100").json()
    assert len(pk["peaks"]) == 100

    tree = client.get("/api/library/ucs-tree").json()
    assert {n["category"] for n in tree} >= {"DOORS", "GUNS", "RAIN"}


def test_exclusive_and_cancel(client):
    # pytest swaps sys.stdout per test phase, replacing the server's tee; re-install.
    client.server.install_output_capture(client.server.jobs)
    demo = client.post("/api/debug/demo-job?seconds=5").json()["job_id"]
    time.sleep(0.3)
    assert client.post(f"/api/cancel/{demo}").json()["message"] == "Cancellation requested"
    rec = _wait(client, demo)
    assert rec["status"] == "cancelled"
    assert any("demo step" in line["line"] for line in rec["console_log"])   # print captured

    # scan + embed share one exclusive slot
    client.post("/api/library/roots", json={"path": str(client.library_root)})
    first = client.post("/api/library/scan", json={})
    second = client.post("/api/library/scan", json={})
    if second.status_code == 409:   # first may already have finished on a fast box
        assert second.json()["detail"]["job_id"] == first.json()["job_id"]
    _wait(client, first.json()["job_id"])


def test_remove_root(client):
    client.post("/api/library/roots", json={"path": str(client.library_root)})
    r = client.delete("/api/library/roots", params={"path": str(client.library_root)})
    assert r.status_code == 200 and r.json()["roots"] == []
