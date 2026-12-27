"""CLAP embeddings (audio and text in one space) via transformers' ClapModel.

Split in two so the embed job can parallelise:

* ``ClapPreparer`` turns decoded windows into model input features (log-mel).
  It runs in DataLoader worker processes, so it is picklable and loads the
  feature extractor lazily in each worker. Mel extraction is numpy on the CPU
  and is the throughput bottleneck, which is why it belongs in workers.
* ``ClapEmbedder`` holds the model on the GPU and turns features (or text)
  into L2-normalised vectors.

``embed_audio`` / ``embed_text`` are the one-shot paths used by search.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from typing import Any

import numpy as np

from dammit.core.gate import Gate

CLAP_SR = 48_000


def resolve_device(pref: str = "auto") -> str:
    import torch

    if pref and pref != "auto":
        return pref
    return "cuda" if torch.cuda.is_available() else "cpu"


class ClapPreparer:
    """Picklable window -> features transform (runs in worker processes)."""

    def __init__(self, model_path: str):
        self.model_path = model_path
        self._fe = None

    def __getstate__(self) -> dict[str, Any]:
        return {"model_path": self.model_path, "_fe": None}

    def _extractor(self):
        if self._fe is None:
            from transformers import ClapFeatureExtractor

            self._fe = ClapFeatureExtractor.from_pretrained(self.model_path)
        return self._fe

    def __call__(self, windows: Sequence[np.ndarray]) -> dict[str, np.ndarray]:
        fe = self._extractor()
        out = fe(list(windows), sampling_rate=CLAP_SR, return_tensors="np")
        feats = {"input_features": out["input_features"].astype(np.float32)}
        if "is_longer" in out:
            feats["is_longer"] = np.asarray(out["is_longer"])
        return feats


class ClapEmbedder:
    def __init__(self, model_path: str, model_id: str, device: str = "auto",
                 dtype: str = "fp16", gate: Gate | None = None):
        import torch

        self.gate = gate or Gate()

        self.model_path = model_path
        self.model_id = model_id
        self.device = resolve_device(device)
        # fp16 halves VRAM and roughly doubles throughput on CUDA; CPU stays fp32.
        self.dtype = torch.float16 if (dtype == "fp16" and self.device != "cpu") else torch.float32
        self._model = None
        self._tok = None
        self._lock = threading.Lock()
        self.preparer = ClapPreparer(model_path)

    def load(self) -> None:
        with self._lock:
            if self._model is not None:
                return
            from transformers import AutoTokenizer, ClapModel

            model = ClapModel.from_pretrained(self.model_path, dtype=self.dtype)
            self._model = model.to(self.device).eval()
            self._tok = AutoTokenizer.from_pretrained(self.model_path)

    def unload(self) -> None:
        import torch

        with self._lock:
            self._model = None
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def dim(self) -> int:
        with self.gate.use():
            self.load()
            return int(self._model.config.projection_dim)

    def embed_features(self, feats: dict[str, np.ndarray]) -> np.ndarray:
        """Features from ClapPreparer (any batch size) -> [n, dim] float32, unit norm."""
        with self.gate.use():
            return self._embed_features(feats)

    def _embed_features(self, feats: dict[str, np.ndarray]) -> np.ndarray:
        import torch

        self.load()
        x = torch.from_numpy(feats["input_features"]).to(self.device, self.dtype)
        kwargs: dict[str, Any] = {}
        if "is_longer" in feats:
            kwargs["is_longer"] = torch.from_numpy(feats["is_longer"]).to(self.device)
        with torch.inference_mode():
            out = self._model.get_audio_features(input_features=x, **kwargs)
        v = out.pooler_output if hasattr(out, "pooler_output") else out
        v = torch.nn.functional.normalize(v.float(), dim=-1)
        return v.cpu().numpy()

    def embed_text(self, texts: Sequence[str]) -> np.ndarray:
        with self.gate.use():
            return self._embed_text(texts)

    def _embed_text(self, texts: Sequence[str]) -> np.ndarray:
        import torch

        self.load()
        tok = self._tok(list(texts), padding=True, truncation=True, return_tensors="pt")
        tok = {k: v.to(self.device) for k, v in tok.items()}
        with torch.inference_mode():
            out = self._model.get_text_features(**tok)
        v = out.pooler_output if hasattr(out, "pooler_output") else out
        v = torch.nn.functional.normalize(v.float(), dim=-1)
        return v.cpu().numpy()

    def embed_audio(self, windows: Sequence[np.ndarray], batch: int = 32) -> np.ndarray:
        """Mono 48 kHz windows -> [n, dim]."""
        outs = []
        for i in range(0, len(windows), batch):
            outs.append(self.embed_features(self.preparer(windows[i:i + batch])))
        return np.concatenate(outs, axis=0) if outs else np.zeros((0, 0), np.float32)


class EmbedderHolder:
    """Lazily constructs the shared embedder (search and the embed job use one copy)."""

    def __init__(self, cfg: dict[str, Any], log=print, gate: Gate | None = None):
        self.cfg = cfg
        self.log = log
        self.gate = gate
        self._emb: ClapEmbedder | None = None
        self._lock = threading.Lock()

    @property
    def model_id(self) -> str:
        return self.cfg["embed"]["model_id"]

    def get(self) -> ClapEmbedder:
        with self._lock:
            if self._emb is None:
                from dammit.utils.download_models import ensure_model

                path = ensure_model(self.model_id, self.cfg, log=self.log)
                e = self.cfg["embed"]
                self._emb = ClapEmbedder(path, self.model_id, e.get("device", "auto"),
                                         e.get("dtype", "fp16"), gate=self.gate)
            return self._emb

    def peek(self) -> ClapEmbedder | None:
        return self._emb

    def unload(self) -> None:
        with self._lock:
            if self._emb is not None:
                self._emb.unload()
