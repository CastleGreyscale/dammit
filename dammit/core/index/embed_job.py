"""Embed every un-embedded library file with CLAP.

Pipeline:
    DataLoader workers (spawned processes)   decode windows (soundfile, seek)
                                             -> mono 48 kHz -> log-mel features
    main thread                              GPU batches of ``batch_windows``
                                             -> unit vectors
    every ``shard_files`` files              write one fp16 .npy shard and
                                             record it in the catalog in one
                                             transaction

Resumable by construction: the catalog's pending query skips files that have a
current embedding, so after a crash or cancel the next run picks up where the
last committed shard ended. Cancel flushes what is already embedded first.

Workers are *spawned*, not forked: the server process has usually already
initialised CUDA, and forking a CUDA process is undefined behaviour.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from dammit.core.audio_io import load_windows
from dammit.core.index.catalog import Catalog
from dammit.core.index.embedder import CLAP_SR, ClapEmbedder
from dammit.core.task import JobCancelled, TaskContext


class _WindowDataset:
    """Map-style dataset: one item per file -> features for all its windows."""

    def __init__(self, items: list[tuple[int, str, str]], preparer: Callable,
                 window_s: float, hop_s: float, max_windows: int):
        self.items = items
        self.preparer = preparer
        self.window_s = window_s
        self.hop_s = hop_s
        self.max_windows = max_windows

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, i: int) -> dict[str, Any]:
        file_id, path, qh = self.items[i]
        try:
            windows, starts = load_windows(path, CLAP_SR, self.window_s, self.hop_s,
                                           self.max_windows)
            feats = self.preparer(windows)
            return {"file_id": file_id, "qh": qh, "feats": feats, "starts": starts, "error": None}
        except Exception as e:  # noqa: BLE001 - a bad file is recorded, not fatal
            return {"file_id": file_id, "qh": qh, "feats": None, "starts": [],
                    "error": f"{type(e).__name__}: {e}"}


def _worker_init(_: int) -> None:
    import torch
    torch.set_num_threads(1)


def _identity(x):
    return x


def vectors_dir(index_dir: Path, model_id: str) -> Path:
    d = index_dir / "vectors" / model_id.replace("/", "__")
    d.mkdir(parents=True, exist_ok=True)
    return d


def run_embedding(
    catalog: Catalog,
    embedder: ClapEmbedder,
    cfg: dict[str, Any],
    index_dir: Path,
    ctx: TaskContext,
    retry_errors: bool = False,
    num_workers: int | None = None,
) -> dict[str, Any]:
    from torch.utils.data import DataLoader

    e = cfg["embed"]
    model_id = embedder.model_id
    pending = catalog.pending_embed(model_id, retry_errors=retry_errors)
    total = len(pending)
    if total == 0:
        ctx.log("Everything is already embedded.", "success")
        return {"embedded": 0, "errors": 0, "windows": 0}

    ctx.log(f"Embedding {total:,} files with {model_id}")
    ctx.set_phase("loading CLAP")
    embedder.load()
    dim = embedder.dim
    out_dir = vectors_dir(index_dir, model_id)

    items = [(r["id"], str(Path(r["root_path"]) / r["rel_path"]), r["quick_hash"])
             for r in pending]
    ds = _WindowDataset(items, embedder.preparer, float(e["window_s"]), float(e["hop_s"]),
                        int(e["max_windows"]))
    workers = int(e.get("decode_workers", 4)) if num_workers is None else num_workers
    loader_kw: dict[str, Any] = {"batch_size": None, "num_workers": workers,
                                 "collate_fn": _identity}
    if workers > 0:
        loader_kw.update(multiprocessing_context="spawn", prefetch_factor=4,
                         worker_init_fn=_worker_init)
    loader = DataLoader(ds, **loader_kw)

    batch_windows = int(e.get("batch_windows", 64))
    shard_files = int(e.get("shard_files", 500))

    # Pending GPU batch: features plus (item, window) bookkeeping.
    gpu_feats: list[dict[str, np.ndarray]] = []
    gpu_owner: list[tuple[int, int]] = []          # (item slot, window idx)
    # Files whose windows are fully embedded, waiting to be written to a shard.
    slots: dict[int, dict[str, Any]] = {}          # slot -> {file_id, qh, starts, vecs[]}
    ready: list[int] = []
    errors: list[tuple[int, str, str]] = []
    stats = {"embedded": 0, "errors": 0, "windows": 0, "shards": 0}
    t0 = time.monotonic()
    slot_seq = 0

    def run_gpu() -> None:
        if not gpu_feats:
            return
        feats = {k: np.concatenate([f[k] for f in gpu_feats], axis=0) for k in gpu_feats[0]}
        vecs = embedder.embed_features(feats)
        for (slot, w), v in zip(gpu_owner, vecs):
            s = slots[slot]
            s["vecs"][w] = v
            s["left"] -= 1
            if s["left"] == 0:
                ready.append(slot)
        gpu_feats.clear()
        gpu_owner.clear()

    def flush_shard() -> None:
        if not ready and not errors:
            return
        done = []
        rows = []
        for slot in ready:
            s = slots.pop(slot)
            wins = []
            for w, (t, v) in enumerate(zip(s["starts"], s["vecs"])):
                wins.append((w, float(t), len(rows)))
                rows.append(v)
            done.append((s["file_id"], s["qh"], wins))
        shard = None
        if rows:
            path = out_dir / f"shard_{int(time.time())}_{uuid.uuid4().hex[:8]}.npy"
            arr = np.stack(rows).astype(np.float16)
            np.save(path, arr)
            shard = (str(path), int(arr.shape[0]), dim)
            stats["shards"] += 1
        catalog.record_embeddings(model_id, shard, done, errors)
        stats["embedded"] += len(done)
        stats["windows"] += len(rows)
        stats["errors"] += len(errors)
        ready.clear()
        errors.clear()

    processed = 0
    try:
        ctx.set_phase("embedding")
        for item in loader:
            processed += 1
            if item["error"]:
                errors.append((item["file_id"], item["qh"], item["error"]))
                if stats["errors"] + len(errors) <= 20:
                    ctx.log(f"file {item['file_id']}: {item['error']}", "warning")
            else:
                feats = item["feats"]
                n = len(item["starts"])
                slot = slot_seq
                slot_seq += 1
                slots[slot] = {"file_id": item["file_id"], "qh": item["qh"],
                               "starts": item["starts"], "vecs": [None] * n, "left": n}
                for w in range(n):
                    gpu_feats.append({k: v[w:w + 1] for k, v in feats.items()})
                    gpu_owner.append((slot, w))
                if len(gpu_owner) >= batch_windows:
                    run_gpu()
            # Bound the work a crash can lose: a shard's worth of files waiting
            # on a part-full GPU batch gets embedded and committed now.
            if len(slots) + len(errors) >= shard_files:
                run_gpu()
                flush_shard()
            if processed % 25 == 0 or processed == total:
                rate = processed / max(1e-6, time.monotonic() - t0)
                ctx.progress(processed, total, f"embedding ({rate:.1f} files/s)")
                ctx.check_cancel()
        run_gpu()
        flush_shard()
    except JobCancelled:
        # Keep the work already done: finish the in-flight GPU batch and commit it.
        ctx.log("Cancelling — saving embedded files so far", "warning")
        run_gpu()
        flush_shard()
        raise

    secs = time.monotonic() - t0
    stats["seconds"] = round(secs, 1)
    stats["files_per_hour"] = round(processed / secs * 3600) if secs > 0 else 0
    ctx.log(
        f"Embedded {stats['embedded']:,} files ({stats['windows']:,} windows, "
        f"{stats['errors']:,} errors) in {secs:.0f}s — {stats['files_per_hour']:,} files/hour",
        "success",
    )
    return stats
