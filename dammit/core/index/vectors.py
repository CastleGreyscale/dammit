"""In-memory vector index over the embedding shards.

At BOOM scale (≈300k files, up to ~12 windows each, realistic ≈1M windows ×
512 dims) the whole matrix is ~1 GB in fp16, so exact search is one matrix
multiply on the GPU: no ANN index, no recall trade-off, no FAISS dependency.

Results are per *file*: a file's score is its best window's score, and the
best window's start time is returned so the UI can audition from the part of
a long file that actually matched.

The store is rebuilt from the catalog lazily after ``invalidate()`` (called
when an embed job finishes). Rows whose file changed on disk drop out
automatically because the catalog only reports windows whose embed_state
quick_hash still matches the file.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from dammit.core.gate import Gate
from dammit.core.index.catalog import Catalog


class VectorStore:
    def __init__(self, catalog: Catalog, model_id: str, device: str = "auto",
                 gate: Gate | None = None):
        self.gate = gate or Gate()
        self.catalog = catalog
        self.model_id = model_id
        self._device_pref = device
        self._lock = threading.Lock()
        self._dirty = True
        self.matrix = None          # torch [N, D]
        self.row_file = None        # torch long [N] -> compact file index
        self.files = np.zeros(0, dtype=np.int64)   # compact index -> file_id
        self.t_start = np.zeros(0, dtype=np.float32)
        self.dim = 0

    # ------------------------------------------------------------------ build
    def invalidate(self) -> None:
        self._dirty = True

    def unload(self) -> None:
        """Off the GPU; the next search loads it from the shards again."""
        with self._lock:
            self._dirty = True
            self.matrix = self.row_file = self._log_nwin = None

    @property
    def size(self) -> int:
        with self.gate.use():
            self.ensure_loaded()
            return 0 if self.matrix is None else int(self.matrix.shape[0])

    def ensure_loaded(self) -> None:
        if not self._dirty:
            return
        with self._lock:
            if self._dirty:
                self._load()
                self._dirty = False

    def _device(self) -> str:
        from dammit.core.index.embedder import resolve_device
        return resolve_device(self._device_pref)

    def _load(self) -> None:
        import torch

        shards, rows = self.catalog.vector_rows(self.model_id)
        if not rows:
            self.matrix = None
            self.row_file = None
            self.files = np.zeros(0, dtype=np.int64)
            self.t_start = np.zeros(0, dtype=np.float32)
            return
        shard_path = {s["id"]: s["path"] for s in shards}
        by_shard: dict[int, list[int]] = {}
        file_ids = np.empty(len(rows), dtype=np.int64)
        t_start = np.empty(len(rows), dtype=np.float32)
        order: list[tuple[int, int]] = []
        for i, r in enumerate(rows):
            by_shard.setdefault(r["shard_id"], []).append(r["row"])
            file_ids[i] = r["file_id"]
            t_start[i] = r["t_start"]
            order.append((r["shard_id"], r["row"]))
        # rows arrive ordered by (shard_id, row), so concatenating each shard's
        # selected rows in shard order lines up with file_ids / t_start.
        parts = []
        for sid in sorted(by_shard):
            path = shard_path.get(sid)
            if path is None or not Path(path).exists():
                raise RuntimeError(f"embedding shard {sid} missing on disk: {path}")
            arr = np.load(path, mmap_mode="r")
            parts.append(np.asarray(arr[np.asarray(by_shard[sid])], dtype=np.float16))
        mat = np.concatenate(parts, axis=0)
        device = self._device()
        dtype = torch.float16 if device != "cpu" else torch.float32
        self.matrix = torch.from_numpy(mat).to(device=device, dtype=dtype)
        uniq, inv = np.unique(file_ids, return_inverse=True)
        self.files = uniq
        self.row_file = torch.from_numpy(inv.astype(np.int64)).to(device)
        self._log_nwin = torch.log(torch.bincount(self.row_file, minlength=len(uniq)).float())
        self.t_start = t_start
        self._row_file_np = inv.astype(np.int64)
        # file index -> its rows, without an O(N) scan per lookup
        self._rows_by_file = np.argsort(self._row_file_np, kind="stable")
        self._file_row_start = np.searchsorted(
            self._row_file_np[self._rows_by_file], np.arange(len(uniq) + 1))
        self.dim = int(mat.shape[1])

    # ------------------------------------------------------------------ query
    def file_vectors(self, file_id: int) -> np.ndarray:
        with self.gate.use():
            return self._file_vectors(file_id)

    def _file_vectors(self, file_id: int) -> np.ndarray:
        self.ensure_loaded()
        if self.matrix is None:
            return np.zeros((0, 0), np.float32)
        idx = np.searchsorted(self.files, file_id)
        if idx >= len(self.files) or self.files[idx] != file_id:
            return np.zeros((0, self.dim), np.float32)
        rows = self._rows_of(idx)
        return self.matrix[torch_index(rows, self.matrix.device)].float().cpu().numpy()

    def _rows_of(self, fi: int) -> np.ndarray:
        return self._rows_by_file[self._file_row_start[fi]:self._file_row_start[fi + 1]]

    def search(
        self,
        queries: np.ndarray,
        limit: int = 200,
        allowed_file_ids: Sequence[int] | None = None,
        exclude_file_ids: Sequence[int] | None = None,
        length_penalty: float = 0.0,
    ) -> list[tuple[int, float, float]]:
        """queries: [Q, D] unit vectors (several = audio query windows; a row's
        score is its best match over them). Returns [(file_id, score, t_start)].

        ``length_penalty`` ranks by ``best - penalty * ln(n_windows)``. The
        returned score stays the raw best-window cosine. Why: a file's score is
        its best window, so a long ambience with 12 windows gets 12 tries at a
        text query, and a 2 s one-shot gets one. On BOOM ONE, "dog barking" and
        "bird chirping" ranked 100-400 s ambiences above every ANMLDog/BIRD file.
        A penalty of 0.03 lifted text P@10 from 0.56 to 0.66 (30 queries, with
        the query-template ensemble). It made no difference for audio->audio
        queries, so only text search passes it."""
        with self.gate.use():
            return self._search(queries, limit, allowed_file_ids, exclude_file_ids,
                                length_penalty)

    def _search(self, queries, limit, allowed_file_ids, exclude_file_ids, length_penalty):
        import torch

        self.ensure_loaded()
        if self.matrix is None or queries.size == 0:
            return []
        q = torch.from_numpy(np.ascontiguousarray(queries, dtype=np.float32))
        q = q.to(self.matrix.device, self.matrix.dtype)
        sims = (self.matrix @ q.T).float()
        sims = sims.max(dim=1).values if sims.dim() == 2 else sims

        n_files = len(self.files)
        if allowed_file_ids is not None or exclude_file_ids:
            ok = torch.ones(n_files, dtype=torch.bool, device=sims.device)
            if allowed_file_ids is not None:
                ok[:] = False
                pos = _positions(self.files, allowed_file_ids)
                if len(pos):
                    ok[torch.from_numpy(pos).to(sims.device)] = True
            if exclude_file_ids:
                pos = _positions(self.files, exclude_file_ids)
                if len(pos):
                    ok[torch.from_numpy(pos).to(sims.device)] = False
            sims = torch.where(ok[self.row_file], sims, torch.full_like(sims, -2.0))

        # Best window per file, then the top files.
        best = torch.full((n_files,), -2.0, device=sims.device)
        best = best.scatter_reduce(0, self.row_file, sims, reduce="amax", include_self=True)
        k = min(limit, n_files)
        rank_by = best - length_penalty * self._log_nwin if length_penalty else best
        _, top_idx = torch.topk(rank_by, k)
        top_scores = best[top_idx].cpu().numpy()
        top_idx = top_idx.cpu().numpy()

        # Locate each top file's best window for t_start.
        sims_np = sims.cpu().numpy()
        out: list[tuple[int, float, float]] = []
        for score, fi in zip(top_scores, top_idx):
            if score <= -1.5:
                break
            rows = self._rows_of(fi)
            br = rows[int(np.argmax(sims_np[rows]))]
            out.append((int(self.files[fi]), float(score), float(self.t_start[br])))
        return out

    def info(self) -> dict[str, Any]:
        loaded = self.matrix is not None
        return {
            "model_id": self.model_id,
            "loaded": loaded and not self._dirty,
            "windows": int(self.matrix.shape[0]) if loaded else 0,
            "files": int(len(self.files)),
            "device": str(self.matrix.device) if loaded else None,
        }


def torch_index(rows: np.ndarray, device):
    import torch
    return torch.from_numpy(np.ascontiguousarray(rows, dtype=np.int64)).to(device)


def _positions(sorted_ids: np.ndarray, ids: Sequence[int]) -> np.ndarray:
    ids = np.asarray(list(ids), dtype=np.int64)
    if ids.size == 0 or sorted_ids.size == 0:
        return np.zeros(0, dtype=np.int64)
    pos = np.searchsorted(sorted_ids, ids)
    pos = np.clip(pos, 0, len(sorted_ids) - 1)
    return pos[sorted_ids[pos] == ids]
