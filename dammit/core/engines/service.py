"""Generate service: one entry point from a request dict to a saved generation.

The web layer starts a GPU job that calls ``GenerateService.run(request, ctx)``.
Everything model-specific stays in the runners; this module resolves the
input sound, picks the runner named by the registry entry, saves the result,
and records enough metadata to reproduce or reuse it.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from dammit.core.engines.generations import GenerationStore, resolve_outputs_dir
from dammit.core.engines.inputs import load_input
from dammit.core.engines.registry import load_models, public_models
from dammit.core.task import TaskContext


def _runner_classes() -> dict[str, type]:
    from dammit.core.engines.ace_step import AceStepRunner
    from dammit.core.engines.ltx2_audio import LTX2AudioRunner
    return {LTX2AudioRunner.family: LTX2AudioRunner, AceStepRunner.family: AceStepRunner}


class GenerateService:
    def __init__(self, cfg: dict[str, Any], catalog=None, log=print,
                 models: dict[str, dict[str, Any]] | None = None, backend=None,
                 runner_classes: dict[str, type] | None = None):
        self.cfg = cfg
        self.catalog = catalog
        self.log = log
        self.models = models if models is not None else load_models()
        self.store = GenerationStore(resolve_outputs_dir(cfg))
        self._backend = backend
        self._runner_classes = runner_classes
        self._runners: dict[str, Any] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ setup
    @property
    def backend(self):
        """The DiffSynth backend, built on first use (its construction is cheap; imports are lazy)."""
        with self._lock:
            if self._backend is None:
                from dammit.core.engines.diffsynth_backend import DiffSynthBackend
                self._backend = DiffSynthBackend(self.cfg, self.models, log=self._backend_log)
            return self._backend

    @staticmethod
    def _backend_log(msg: str, level: str = "info") -> None:
        # Plain print: inside a job thread the server's output capture routes
        # stdout into that job's console, so backend messages land beside the
        # runner's own ctx.log lines.
        tag = "" if level == "info" else f"{level.upper()}: "
        print(f"[backend] {tag}{msg}", flush=True)

    def runner_for(self, entry: dict[str, Any]):
        name = entry.get("runner")
        classes = self._runner_classes or _runner_classes()
        if name not in classes:
            raise ValueError(f"No runner '{name}' (known: {sorted(classes)})")
        if name not in self._runners:
            self._runners[name] = classes[name](self.backend)
        return self._runners[name]

    def reload_models(self) -> None:
        self.models = load_models()
        if self._backend is not None:
            self._backend.models = self.models

    def list_models(self) -> list[dict[str, Any]]:
        return public_models(self.models, self.cfg.get("models_root"))

    def loaded(self) -> list[str]:
        return self._backend.loaded() if self._backend is not None else []

    def on_gpu(self) -> list[str]:
        return self._backend.on_gpu() if self._backend is not None else []

    def free_gpu(self) -> None:
        if self._backend is not None:
            self._backend.free_gpu()

    def unload(self) -> list[str]:
        return self._backend.unload_all() if self._backend is not None else []

    # ------------------------------------------------------------------ run
    def run(self, request: dict[str, Any], ctx: TaskContext) -> dict[str, Any]:
        model_key = request.get("model")
        if model_key not in self.models:
            raise ValueError(f"Unknown model '{model_key}'")
        entry = self.models[model_key]
        if not entry.get("enabled", True):
            raise ValueError(f"Model '{model_key}' is disabled in models.json")
        runner = self.runner_for(entry)

        input_audio = None
        if request.get("input"):
            input_audio = load_input(request["input"], float(entry.get("max_seconds", 20)),
                                     catalog=self.catalog, generations=self.store)
            ctx.log(f"Input: {input_audio.source['label']} "
                    f"[{input_audio.source['start']:.2f}–{input_audio.source['end']:.2f}s] "
                    f"{input_audio.samples.shape[0]}ch @ {input_audio.sample_rate} Hz")

        gen_id = self.store.new_id()
        t0 = time.time()
        result = runner.generate(model_key, entry, request, ctx, input_audio=input_audio)
        meta = self.store.save(gen_id, result.audio, result.sample_rate, {
            "model": model_key,
            "model_label": entry.get("label", model_key),
            "created_at": t0,
            "params": result.params,
            "input": input_audio.source if input_audio else None,
            "timings": result.timings,
            "elapsed": round(time.time() - t0, 2),
        })
        ctx.log(f"Saved generation {gen_id} ({meta['duration']:.2f}s, peak {meta['peak']:.3f})",
                "success")
        return {"generation": meta}
