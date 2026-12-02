"""Match detected events against the library with CLAP.

Each event is embedded from its own audio. Events longer than one CLAP window
become several windows, and VectorStore takes the best over them. The query
hits the window-level index, so a short event can land inside a long library
file, at the window that contains it (``match_t``).

UCS hints: CLAP zero-shot over the 753 UCS subcategory prompts
(``category_text_prompts``), using the same "This is a sound of …" template
as text search. The top few are shown per event and can restrict a re-match.
They are hints, not filters, unless asked for.
"""

from __future__ import annotations

import threading
from typing import Any

import numpy as np

from dammit.core.audio_io import window_starts
from dammit.core.index.embedder import CLAP_SR
from dammit.core.index.ucs import category_text_prompts, get_table


class EventMatcher:
    def __init__(self, catalog, store, embedders, cfg: dict[str, Any]):
        self.catalog = catalog
        self.store = store
        self.embedders = embedders
        self.cfg = cfg
        self._ucs_vecs: np.ndarray | None = None
        self._ucs_ids: list[str] = []
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ helpers
    def event_windows(self, mono48: np.ndarray, start: float, end: float) -> list[np.ndarray]:
        e = self.cfg["embed"]
        seg = mono48[int(start * CLAP_SR):max(int(end * CLAP_SR), int(start * CLAP_SR) + 1)]
        dur = len(seg) / CLAP_SR
        wins = []
        for t in window_starts(dur, float(e["window_s"]), float(e["hop_s"]), 6):
            w = seg[int(t * CLAP_SR):int((t + float(e["window_s"])) * CLAP_SR)]
            if len(w):
                wins.append(w)
        return wins or [seg]

    def embed_event(self, mono48: np.ndarray, start: float, end: float) -> np.ndarray:
        q = np.asarray(self.embedders.get().embed_audio(self.event_windows(mono48, start, end)),
                       dtype=np.float32)
        return q / np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-8)

    def _ucs(self) -> tuple[list[str], np.ndarray]:
        with self._lock:
            if self._ucs_vecs is None:
                pairs = category_text_prompts()
                template = self.cfg["search"].get("text_template") or "{}"
                emb = self.embedders.get()
                vecs = []
                texts = [template.format(p) if "{}" in template else p for _, p in pairs]
                for i in range(0, len(texts), 128):
                    vecs.append(np.asarray(emb.embed_text(texts[i:i + 128]), dtype=np.float32))
                v = np.concatenate(vecs)
                self._ucs_vecs = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-8)
                self._ucs_ids = [c for c, _ in pairs]
            return self._ucs_ids, self._ucs_vecs

    def ucs_guess(self, q: np.ndarray, k: int = 3) -> list[dict[str, Any]]:
        ids, vecs = self._ucs()
        scores = (vecs @ q.T).max(axis=1)
        table = get_table()
        out = []
        for i in np.argsort(-scores)[:k]:
            c = table.lookup(ids[i])
            out.append({"catid": ids[i], "category": c.category if c else "",
                        "subcategory": c.subcategory if c else "", "score": round(float(scores[i]), 4)})
        return out

    # ------------------------------------------------------------------ match
    def candidates(self, q: np.ndarray, k: int = 8, filters: dict[str, Any] | None = None,
                   exclude: list[int] | None = None) -> list[dict[str, Any]]:
        allowed = None
        if filters and self.catalog.has_filters(filters):
            allowed = self.catalog.filtered_ids(filters)
        hits = self.store.search(q, limit=k, allowed_file_ids=allowed, exclude_file_ids=exclude)
        rows = {r["id"]: r for r in self.catalog.get_files([fid for fid, _, _ in hits])}
        out = []
        for fid, score, t in hits:
            r = rows.get(fid)
            if r is None:
                continue
            out.append({
                "file_id": fid, "score": round(float(score), 4), "match_t": round(float(t), 3),
                "filename": r.get("filename"), "fx_name": r.get("fx_name"),
                "description": r.get("description"), "ucs_catid": r.get("ucs_catid"),
                "duration": r.get("duration"), "library": r.get("library"),
                "root_online": r.get("root_online"),
            })
        return out

    def text_candidates(self, text: str, k: int = 8, filters: dict[str, Any] | None = None,
                        searcher=None, q: np.ndarray | None = None) -> list[dict[str, Any]]:
        """Re-match from a description (hybrid search), for when audio matching misses.

        With ``q`` (the event's embedding), the top 50 text hits are re-ranked
        by reciprocal-rank fusion with their audio similarity to the event.
        Text decides *what*, audio decides *which take*, and a text hit that
        sounds nothing like the event sinks. CLAP ranks "Goat Chew" second for
        "footsteps wet" on BOOM ONE, but it doesn't sound like a footstep.
        """
        pool = max(50, k) if q is not None else k
        res = searcher.search(text, mode="hybrid", filters=filters, limit=pool)["results"]
        if q is not None and res:
            audio = {}
            for r in res:
                v = self.store.file_vectors(r["id"])
                audio[r["id"]] = float((v @ q.T).max()) if v.size else -1.0
            by_audio = {fid: i for i, fid in enumerate(sorted(audio, key=audio.get, reverse=True))}
            for i, r in enumerate(res):
                r["_fused"] = 1 / (60 + i + 1) + 1 / (60 + by_audio[r["id"]] + 1)
                r["audio_score"] = round(audio[r["id"]], 4)
            res.sort(key=lambda r: r["_fused"], reverse=True)
        return [{
            "file_id": r["id"], "score": round(float(r.get("_fused", r["score"])), 5),
            "match_t": r.get("match_t") or 0.0, "audio_score": r.get("audio_score"),
            "filename": r.get("filename"), "fx_name": r.get("fx_name"),
            "description": r.get("description"), "ucs_catid": r.get("ucs_catid"),
            "duration": r.get("duration"), "library": r.get("library"),
            "root_online": r.get("root_online"),
        } for r in res[:k]]

    def match_events(self, mono48: np.ndarray, events: list[dict[str, Any]], k: int = 8,
                     filters: dict[str, Any] | None = None, ctx=None) -> None:
        """Fill ``candidates`` and ``ucs`` on each event dict, in place."""
        for i, ev in enumerate(events):
            if ctx is not None:
                ctx.check_cancel()
                ctx.progress(i, len(events), f"matching events {i + 1}/{len(events)}")
            q = self.embed_event(mono48, ev["start"], ev["end"])
            ev["ucs"] = self.ucs_guess(q)
            ev["candidates"] = self.candidates(q, k=k, filters=filters)
