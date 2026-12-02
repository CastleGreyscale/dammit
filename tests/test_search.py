from __future__ import annotations

import numpy as np
import pytest

from dammit.core.audio_io import compute_peaks, stream_wav16, window_starts
from dammit.core.index.embed_job import run_embedding
from dammit.core.index.scanner import scan_library
from dammit.core.index.search import Searcher
from dammit.core.index.vectors import VectorStore
from dammit.core.task import TaskContext

from .conftest import write_rf64


class _Holder:
    def __init__(self, emb):
        self.emb = emb
        self.model_id = emb.model_id

    def get(self):
        return self.emb


@pytest.fixture
def indexed(catalog, cfg, ucs, library, fake_embedder, tmp_path):
    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    scan_library(catalog, cfg, TaskContext(), ucs)
    stats = run_embedding(catalog, fake_embedder, cfg, tmp_path / "index", TaskContext(),
                          num_workers=0)
    store = VectorStore(catalog, fake_embedder.model_id, device="cpu")
    searcher = Searcher(catalog, cfg, _Holder(fake_embedder), store)
    return searcher, stats


def _ids(catalog, text):
    return [fid for fid, _ in catalog.search_fts(text, None)]


def test_fts_basic(catalog, cfg, ucs, library):
    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    scan_library(catalog, cfg, TaskContext(), ucs)
    assert len(_ids(catalog, "door")) == 2               # description + UCS category
    assert len(_ids(catalog, "slam")) == 2
    oak = _ids(catalog, "oak")
    assert len(oak) == 1
    # AND matches rank first; OR matches follow only below them (small result sets)
    assert _ids(catalog, "oak slam")[0] == oak[0]
    scores = dict(catalog.search_fts("oak slam", None))
    assert sum(1 for v in scores.values() if v > -500) == 1
    assert len(_ids(catalog, "DOORWood")) == 1           # CatID
    assert len(_ids(catalog, "wood")) == 1               # split CatID / subcategory
    assert len(_ids(catalog, "pist")) == 1               # prefix
    assert len(_ids(catalog, "B00M")) == 3               # creator id in filename
    assert len(_ids(catalog, "rain tin")) == 1
    assert _ids(catalog, "") and len(_ids(catalog, "")) == 4   # browse
    # Filters
    door = catalog.search_fts("", {"category": "DOORS"})
    assert len(door) == 2
    stereo = catalog.search_fts("", {"channels": "stereo"})
    assert len(stereo) == 1
    long = catalog.search_fts("", {"min_duration": 1.0})
    assert len(long) == 1


def test_ucs_suggestions_and_tree(catalog, cfg, ucs, library):
    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    scan_library(catalog, cfg, TaskContext(), ucs)
    sug = catalog.suggest_ucs("door")
    assert sug and all("DOOR" in (s["category"] + s["subcategory"]) for s in sug)
    assert catalog.suggest_ucs("wood door")[0]["catid"] == "DOORWood"
    tree = {n["category"]: n for n in catalog.ucs_tree()}
    assert tree["DOORS"]["n"] == 2
    assert {s["catid"] for s in tree["DOORS"]["subs"]} == {"DOORWood", "DOORMetl"}


def test_embedding_and_resume(indexed, catalog, fake_embedder, cfg, tmp_path):
    _, stats = indexed
    assert stats["embedded"] == 4
    assert stats["errors"] == 0
    assert catalog.stats(fake_embedder.model_id)["embedded"] == 4
    # Nothing pending on a second run.
    again = run_embedding(catalog, fake_embedder, cfg, tmp_path / "index", TaskContext(),
                          num_workers=0)
    assert again["embedded"] == 0
    # 1.5 s rain file with 1 s windows / 0.5 s hop -> windows at 0, 0.5 (+ none: tail < 1 s)
    rows = catalog.conn().execute(
        "SELECT count(*) FROM embeddings e JOIN files f ON f.id=e.file_id "
        "WHERE f.filename LIKE 'rain%'").fetchone()[0]
    assert rows == 2


def test_semantic_and_similar(indexed, catalog):
    searcher, _ = indexed
    # FakeEmbedder text is a frequency: 1200 Hz should find the steel hatch first.
    res = searcher.search("1200", mode="semantic")
    assert res["mode"] == "semantic"
    assert res["results"][0]["filename"].startswith("DOORMetl")
    assert res["results"][0]["match_t"] == 0.0

    oak = _ids(catalog, "oak")[0]
    sim = searcher.similar(oak)
    ids = [r["id"] for r in sim["results"]]
    assert oak not in ids and len(ids) == 3

    # Filters restrict semantic results too.
    res = searcher.search("1200", mode="semantic", filters={"channels": "stereo"})
    assert [r["filename"][:6] for r in res["results"]] == ["GUNPis"]


def test_hybrid_fuses_both(indexed):
    searcher, _ = indexed
    res = searcher.search("door", mode="hybrid")
    assert res["mode"] == "hybrid"
    names = [r["filename"][:4] for r in res["results"]]
    assert names[:2] == ["DOOR", "DOOR"]


def test_metadata_fallback_without_embeddings(catalog, cfg, ucs, library, fake_embedder):
    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    scan_library(catalog, cfg, TaskContext(), ucs)
    store = VectorStore(catalog, fake_embedder.model_id, device="cpu")
    s = Searcher(catalog, cfg, _Holder(fake_embedder), store)
    res = s.search("door", mode="semantic")
    assert res["mode"] == "metadata"
    assert res["notes"]
    assert len(res["results"]) == 2


def test_changed_file_drops_out_of_vectors(indexed, catalog, fake_embedder):
    searcher, _ = indexed
    oak = _ids(catalog, "oak")[0]
    with catalog.conn() as c:
        c.execute("UPDATE files SET quick_hash='changed' WHERE id=?", (oak,))
    searcher.store.invalidate()
    # 3 x 0.5 s files (1 window each) + 1.5 s rain (2 windows) = 5; minus oak's 1.
    assert searcher.store.size == 4
    assert searcher.store.info()["files"] == 3
    assert oak not in [r["id"] for r in searcher.search("440", mode="semantic")["results"]]
    assert [r["id"] for r in catalog.pending_embed(fake_embedder.model_id)] == [oak]


def test_window_starts():
    assert window_starts(5.0, 10.0, 5.0, 12) == [0.0]
    assert window_starts(20.0, 10.0, 5.0, 12) == [0.0, 5.0, 10.0]
    assert window_starts(22.5, 10.0, 5.0, 12) == [0.0, 5.0, 10.0, 12.5]
    long = window_starts(600.0, 10.0, 5.0, 4)
    assert long == [0.0, pytest.approx(196.6667, rel=1e-3), pytest.approx(393.333, rel=1e-3),
                    590.0]


def test_peaks_and_transcode(tmp_path, library):
    p = library / "Misc" / "rain_on_tin_roof_01.wav"
    pk = compute_peaks(p, 100)
    assert len(pk["peaks"]) == 100
    assert pk["duration"] == pytest.approx(1.5)
    arr = np.array(pk["peaks"])
    assert arr[:, 0].min() < -0.4 and arr[:, 1].max() > 0.4

    rf = write_rf64(tmp_path / "rf.wav", seconds=0.25, channels=2)
    data = b"".join(stream_wav16(rf))
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    assert len(data) == 44 + 12000 * 2 * 2


def _manual_store(vectors: np.ndarray, file_of_row: list[int]) -> VectorStore:
    """A VectorStore over hand-made rows, bypassing the catalog."""
    import torch

    store = VectorStore(None, "fake/clap", device="cpu")
    files, inv = np.unique(np.asarray(file_of_row), return_inverse=True)
    store.matrix = torch.from_numpy(vectors.astype(np.float32))
    store.files = files
    store.row_file = torch.from_numpy(inv.astype(np.int64))
    store._log_nwin = torch.log(torch.bincount(store.row_file).float())
    store.t_start = np.arange(len(file_of_row), dtype=np.float32)
    store._rows_by_file = np.argsort(inv, kind="stable")
    store._file_row_start = np.searchsorted(inv[store._rows_by_file], np.arange(len(files) + 1))
    store.dim = vectors.shape[1]
    store._dirty = False
    return store


def test_length_penalty_ranks_one_shot_over_long_file():
    q = np.array([[1.0, 0.0]], dtype=np.float32)
    hit = [0.80, 0.60]                 # a window scoring 0.80, and one scoring 0.60
    other = [0.0, 1.0]
    # File 1: 12 windows, best 0.81. File 2: a single window at 0.80.
    rows = [hit] + [other] * 10 + [[0.81, 0.586]]
    store = _manual_store(np.array(rows + [hit]), [1] * 12 + [2])
    assert [f for f, _, _ in store.search(q)] == [1, 2]
    ranked = store.search(q, length_penalty=0.03)
    assert [f for f, _, _ in ranked] == [2, 1]
    assert ranked[1][1] == pytest.approx(0.81, abs=1e-6)   # reported score stays raw cosine
    assert ranked[1][2] == 11.0                               # and t_start is the best window's


def test_text_query_averages_template(indexed):
    searcher, _ = indexed
    emb = searcher.embedders.get()
    searcher.cfg["search"]["text_template"] = "This is a sound of {}"
    v = searcher._text_query("door")
    both = emb.embed_text(["door", "This is a sound of door"]).mean(axis=0)
    assert np.allclose(v[0], both / np.linalg.norm(both), atol=1e-6)
    assert np.isclose(np.linalg.norm(v), 1.0)
    searcher.cfg["search"]["text_template"] = ""
    assert np.allclose(searcher._text_query("door")[0], emb.embed_text(["door"])[0], atol=1e-6)


def test_fts_stopwords_plurals_and_or_fallback(catalog, cfg, ucs, library):
    cfg["library_roots"] = [{"path": str(library), "label": "BOOM"}]
    scan_library(catalog, cfg, TaskContext(), ucs)
    assert len(_ids(catalog, "slams")) == 2                 # plural trimmed: matches "slam"
    assert _ids(catalog, "the oak slam")[0] == _ids(catalog, "oak")[0]   # stopword dropped
    # "oak" + an unknown word: AND finds nothing, OR fallback still returns the oak file first
    ids = _ids(catalog, "oak pavement")
    assert ids and ids[0] == _ids(catalog, "oak")[0]
