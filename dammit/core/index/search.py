"""Library search: metadata (FTS5), semantic (CLAP), and hybrid.

* metadata  — FTS5 over filename, bext description, FXName, UCS names,
              keywords, library. Exact words win; zero model cost.
* semantic  — CLAP text embedding vs. every embedded window. Finds "heavy
              wooden door slam" even when the file says "DOORWood_Barn Oak
              Close Hit".
* hybrid    — reciprocal rank fusion (RRF) of the two lists: score =
              Σ 1/(k + rank). Robust to the two scores living on different
              scales, which is why RRF and not a weighted sum.

Semantic needs embeddings; when there are none, the search degrades to
metadata and says so in ``notes`` rather than failing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from dammit.core.audio_io import load_windows
from dammit.core.index.catalog import Catalog
from dammit.core.index.embedder import CLAP_SR, EmbedderHolder
from dammit.core.index.vectors import VectorStore

MODES = ("metadata", "semantic", "hybrid")


class Searcher:
    def __init__(self, catalog: Catalog, cfg: dict[str, Any], embedders: EmbedderHolder,
                 store: VectorStore):
        self.catalog = catalog
        self.cfg = cfg
        self.embedders = embedders
        self.store = store

    @property
    def rrf_k(self) -> int:
        return int(self.cfg["search"].get("rrf_k", 60))

    def semantic_ready(self) -> bool:
        try:
            return self.store.size > 0
        except Exception:  # noqa: BLE001 - a broken shard shouldn't break metadata search
            return False

    def _allowed(self, filters: dict[str, Any] | None) -> list[int] | None:
        if not self.catalog.has_filters(filters):
            return None
        return self.catalog.filtered_ids(filters)

    def _hydrate(self, ranked: list[tuple[int, float, float | None]],
                 extra: dict[int, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        rows = self.catalog.get_files([fid for fid, _, _ in ranked])
        by_id = {r["id"]: r for r in rows}
        out = []
        for fid, score, t in ranked:
            r = by_id.get(fid)
            if r is None:
                continue
            r = dict(r)
            r["score"] = round(float(score), 5)
            r["match_t"] = t
            if extra and fid in extra:
                r.update(extra[fid])
            out.append(r)
        return out

    # ------------------------------------------------------------------ text
    def search(self, text: str, mode: str = "hybrid", filters: dict[str, Any] | None = None,
               limit: int | None = None) -> dict[str, Any]:
        limit = int(limit or self.cfg["search"].get("default_limit", 200))
        mode = mode if mode in MODES else "hybrid"
        notes: list[str] = []
        text = (text or "").strip()

        if mode != "metadata" and not text:
            mode = "metadata"  # nothing to embed: browse
        if mode != "metadata" and not self.semantic_ready():
            notes.append("No embeddings yet — run Embed for semantic search. Showing metadata.")
            mode = "metadata"

        meta_hits: list[tuple[int, float]] = []
        sem_hits: list[tuple[int, float, float]] = []
        if mode in ("metadata", "hybrid"):
            meta_hits = self.catalog.search_fts(text, filters, limit=limit)
        if mode in ("semantic", "hybrid"):
            sem_hits = self.store.search(
                self._text_query(text), limit=limit, allowed_file_ids=self._allowed(filters),
                length_penalty=float(self.cfg["search"].get("text_length_penalty", 0.0)))

        if mode == "metadata":
            ranked = [(fid, s, None) for fid, s in meta_hits]
        elif mode == "semantic":
            ranked = sem_hits
        else:
            ranked = self._fuse(meta_hits, sem_hits, limit)

        return {
            "mode": mode,
            "results": self._hydrate(ranked),
            "suggestions": self.catalog.suggest_ucs(text) if text else [],
            "notes": notes,
        }

    def _text_query(self, text: str) -> np.ndarray:
        """Embed the raw query and a captioned version, average them, and renormalise.

        LAION-CLAP was trained on captions like "This is a sound of X". On BOOM
        ONE, the raw query alone scored P@10 0.51 and the template alone 0.56.
        Each wins on different queries ("gunshot" raw 10/10 vs template 4/10;
        "dog barking" raw 0/10 vs template 9/10), so the average beats both:
        0.58, and 0.66 with the length penalty.
        """
        template = self.cfg["search"].get("text_template") or ""
        prompts = [text] + ([template.format(text)] if "{}" in template else [])
        v = np.asarray(self.embedders.get().embed_text(prompts), dtype=np.float32).mean(axis=0)
        return (v / max(float(np.linalg.norm(v)), 1e-8))[None, :]

    def _fuse(self, meta_hits: list[tuple[int, float]], sem_hits: list[tuple[int, float, float]],
              limit: int) -> list[tuple[int, float, float | None]]:
        k = self.rrf_k
        score: dict[int, float] = {}
        t_of: dict[int, float | None] = {}
        for rank, (fid, _) in enumerate(meta_hits):
            score[fid] = score.get(fid, 0.0) + 1.0 / (k + rank + 1)
            t_of.setdefault(fid, None)
        for rank, (fid, _, t) in enumerate(sem_hits):
            score[fid] = score.get(fid, 0.0) + 1.0 / (k + rank + 1)
            t_of[fid] = t
        best = sorted(score.items(), key=lambda kv: kv[1], reverse=True)[:limit]
        return [(fid, s, t_of.get(fid)) for fid, s in best]

    # ------------------------------------------------------------------ audio
    def similar(self, file_id: int, filters: dict[str, Any] | None = None,
                limit: int | None = None) -> dict[str, Any]:
        limit = int(limit or self.cfg["search"].get("default_limit", 200))
        if not self.semantic_ready():
            return {"mode": "similar", "results": [], "suggestions": [],
                    "notes": ["No embeddings yet — run Embed first."]}
        vecs = self.store.file_vectors(file_id)
        if vecs.size == 0:
            return {"mode": "similar", "results": [], "suggestions": [],
                    "notes": ["This file has no embedding yet — run Embed."]}
        hits = self.store.search(vecs, limit=limit, allowed_file_ids=self._allowed(filters),
                                 exclude_file_ids=[file_id])
        return {"mode": "similar", "results": self._hydrate(hits), "suggestions": [], "notes": []}

    def by_audio(self, path: str | Path, filters: dict[str, Any] | None = None,
                 limit: int | None = None, max_windows: int = 6) -> dict[str, Any]:
        limit = int(limit or self.cfg["search"].get("default_limit", 200))
        if not self.semantic_ready():
            return {"mode": "audio", "results": [], "suggestions": [],
                    "notes": ["No embeddings yet — run Embed first."]}
        e = self.cfg["embed"]
        windows, _ = load_windows(path, CLAP_SR, float(e["window_s"]), float(e["hop_s"]),
                                  max_windows)
        q = self.embedders.get().embed_audio(windows)
        hits = self.store.search(np.asarray(q), limit=limit,
                                 allowed_file_ids=self._allowed(filters))
        return {"mode": "audio", "results": self._hydrate(hits), "suggestions": [], "notes": []}
