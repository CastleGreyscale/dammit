"""Dialogue / effects separation with HTDemucs (DiffSynth's bundled copy).

HTDemucs is a music separator (drums / bass / other / vocals). There is no
cinematic DME separator in DiffSynth, so this is the honest compromise:
- dialogue = the vocals stem, which handles speech well;
- effects = drums + bass + other, everything that isn't voice.

Music in a scratch track lands in "effects". LTX-2.5 generations rarely carry
a score, and the detector only cares about transients and energy.

The stems are rebuilt from demucs' raw outputs, de-normalised but not rescaled.
DiffSynth's ``extract_track`` divides by the peak when it exceeds 1, which
would break dialogue + effects == mix. Weights: DiffSynth-Studio/Demucs-
Repackage (ModelScope, 84 MB) under models_root.
"""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

DEMUCS_REL = "DiffSynth-Studio/Demucs-Repackage/model.safetensors"


class Separator:
    def __init__(self, models_root: str, device: str = "cuda"):
        self.path = Path(models_root) / DEMUCS_REL
        self.device = device
        self._model = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.path.exists()

    def _load(self):
        with self._lock:
            if self._model is None:
                import torch
                from diffsynth import load_model
                from diffsynth.models.demucs import HTDemucs

                dev = self.device if torch.cuda.is_available() else "cpu"
                self._model = load_model(HTDemucs, str(self.path), torch_dtype=torch.float32, device=dev)
                self._model.eval()
            return self._model

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def unload(self) -> None:
        with self._lock:
            self._model = None

    def separate(self, audio: np.ndarray, sr: int) -> dict[str, np.ndarray]:
        """audio [C, T] → {"dialogue": [2, T], "effects": [2, T]} at ``sr``."""
        import torch
        import torchaudio
        from diffsynth.models.demucs import apply_model

        model = self._load()
        dev = next(model.parameters()).device
        x = torch.from_numpy(np.ascontiguousarray(audio, dtype=np.float32))
        if x.shape[0] == 1:
            x = x.repeat(2, 1)
        elif x.shape[0] > 2:
            x = x[:2]
        n = x.shape[1]
        x44 = torchaudio.functional.resample(x, sr, model.samplerate) if sr != model.samplerate else x
        ref = x44.mean(0)
        mean, std = ref.mean(), ref.std() + 1e-8
        with torch.no_grad():
            out = apply_model(model, ((x44 - mean) / std)[None].to(dev), shifts=1, split=True,
                              overlap=0.25, device=dev, progress=False)[0]
        out = (out * std + mean).float().cpu()           # [sources, 2, T44]
        stems = dict(zip(model.sources, out, strict=False))
        dialogue = stems["vocals"]
        effects = sum(v for k, v in stems.items() if k != "vocals")
        res = {}
        for name, s in (("dialogue", dialogue), ("effects", effects)):
            if sr != model.samplerate:
                s = torchaudio.functional.resample(s, model.samplerate, sr)
            arr = np.zeros((2, n), np.float32)
            m = min(n, s.shape[1])
            arr[:, :m] = s[:, :m].numpy()
            res[name] = arr
        return res
