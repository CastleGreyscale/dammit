"""DiffSynth backend: build, cache and evict pipelines from the model registry.

A trimmed port of FUK's ``core/diffsynth_backend.py``. Kept from FUK:
- registry-driven ``from_pretrained`` (components → ModelConfig, tokenizer/processor)
- VRAM presets mapped onto DiffSynth's four-state offload config
- an LRU pipeline cache keyed by ``model:preset``
- the vram_limit arithmetic (see ``_vram_limit``)
- ``DIFFSYNTH_SKIP_DOWNLOAD`` (weights come from FUK's shared models_root)
- both allocator env var spellings

Left out until something needs them: LoRAs, FP8 compute, NF4, latent capture
and the encode cache.

Pipeline classes import lazily by name. Importing DiffSynth costs seconds, and
the server shouldn't pay that until the first generation.
"""

from __future__ import annotations

import gc
import importlib
import inspect
import os
import threading
import time
from typing import Any

from dammit.core.engines.registry import load_models

# pipeline name in models.json -> (module, class)
PIPELINES: dict[str, tuple[str, str]] = {
    "ltx2": ("diffsynth.pipelines.ltx2_audio_video", "LTX2AudioVideoPipeline"),
    "ace_step": ("diffsynth.pipelines.ace_step", "AceStepPipeline"),
}

# FUK found that torch 2.9+cu130 only parses the deprecated spelling, despite
# its own warning. Set both; see FUK's _setup_diffsynth_env for the evidence.
ALLOC_CONF_VARS = ("PYTORCH_CUDA_ALLOC_CONF", "PYTORCH_ALLOC_CONF")

DEFAULT_PRESETS: dict[str, dict[str, Any]] = {
    "none": {"label": "None — everything on GPU", "config": None},
    "low": {
        "label": "Low — CPU offload (bf16)",
        "config": {
            "offload_dtype": "bfloat16", "offload_device": "cpu",
            "onload_dtype": "bfloat16", "onload_device": "cpu",
            "preparing_dtype": "bfloat16", "preparing_device": "cuda",
            "computation_dtype": "bfloat16", "computation_device": "cuda",
        },
    },
    "fp8": {
        "label": "FP8 — CPU offload, fp8 weights",
        "config": {
            "offload_dtype": "float8_e4m3fn", "offload_device": "cpu",
            "onload_dtype": "float8_e4m3fn", "onload_device": "cpu",
            "preparing_dtype": "float8_e4m3fn", "preparing_device": "cuda",
            "computation_dtype": "bfloat16", "computation_device": "cuda",
        },
        # Like FUK's fp8_weights: only the denoiser is stored in fp8. Rounding
        # the text encoder or audio VAE would show up in the output.
        "denoiser_only": True,
    },
    "disk": {
        "label": "Disk — offload to disk (slowest, least RAM)",
        "config": {
            "offload_dtype": "disk", "offload_device": "disk",
            "onload_dtype": "bfloat16", "onload_device": "cpu",
            "preparing_dtype": "bfloat16", "preparing_device": "cuda",
            "computation_dtype": "bfloat16", "computation_device": "cuda",
        },
    },
}

# Pattern fragments that mark a denoiser component (FUK's _DENOISER_PATTERN_MARKERS).
DENOISER_MARKERS = ("transformer", "diffusion_models", "dit")


class DiffSynthBackend:
    def __init__(self, cfg: dict[str, Any], models: dict[str, dict[str, Any]] | None = None,
                 log=print):
        self.cfg = cfg
        self.models = models if models is not None else load_models()
        self.log = log
        self.pipelines: dict[str, Any] = {}     # cache_key -> pipeline, LRU order
        self.lock = threading.RLock()
        self._env_ready = False

    # ------------------------------------------------------------------ config
    @property
    def vram_cfg(self) -> dict[str, Any]:
        return self.cfg.get("generate", {}).get("vram", {})

    def presets(self) -> dict[str, dict[str, Any]]:
        merged = dict(DEFAULT_PRESETS)
        merged.update(self.vram_cfg.get("presets", {}))
        return merged

    def entry(self, model_key: str) -> dict[str, Any]:
        if model_key not in self.models:
            raise ValueError(f"Unknown model '{model_key}'. Known: {sorted(self.models)}")
        return self.models[model_key]

    def resolve_preset(self, name: str | None) -> str:
        name = name or self.vram_cfg.get("preset", "low")
        if name not in self.presets():
            self.log(f"Unknown VRAM preset '{name}', using 'low'", "warning")
            name = "low"
        return name

    def cache_key(self, model_key: str, preset: str | None) -> str:
        return f"{model_key}:{self.resolve_preset(preset)}"

    # ------------------------------------------------------------------ env
    def _setup_env(self) -> None:
        if self._env_ready:
            return
        root = self.cfg.get("models_root") or ""
        if not root:
            raise RuntimeError("models_root is not set in defaults.json — DiffSynth has no weights.")
        os.environ["DIFFSYNTH_MODEL_BASE_PATH"] = root
        os.environ["DIFFSYNTH_SKIP_DOWNLOAD"] = "TRUE"
        for var in ALLOC_CONF_VARS:
            os.environ.setdefault(var, "expandable_segments:True")
        # One storage per tensor in DiffSynth 2.2's safetensors reader. Its
        # default packs up to 1 GB of tensors into one slab, and VRAM management
        # deep-copies offloaded layers, cloning the whole slab each time (3x
        # slower steps in FUK; see FUK's _setup_diffsynth_env). Read at import,
        # and pipelines import after this.
        os.environ.setdefault("DIFFSYNTH_SAFETENSORS_IO_SEGMENT", "0")
        self._env_ready = True

    def pipeline_class(self, pipeline_name: str):
        if pipeline_name not in PIPELINES:
            raise ValueError(f"Unknown pipeline '{pipeline_name}'. Known: {sorted(PIPELINES)}")
        mod_name, cls_name = PIPELINES[pipeline_name]
        mod = importlib.import_module(mod_name)
        return getattr(mod, cls_name), mod.ModelConfig

    # ------------------------------------------------------------------ build
    def _offload_kwargs(self, preset: dict[str, Any]) -> dict[str, Any] | None:
        conf = preset.get("config")
        if not conf:
            return None
        import torch

        dtypes = {"bfloat16": torch.bfloat16, "float16": torch.float16,
                  "float8_e4m3fn": torch.float8_e4m3fn, "float8": torch.float8_e4m3fn}
        return {k: (dtypes.get(v, v) if k.endswith("_dtype") and v != "disk" else v)
                for k, v in conf.items()}

    def build_model_configs(self, entry: dict[str, Any], preset_name: str, ModelConfig) -> list:
        preset = self.presets()[preset_name]
        offload = self._offload_kwargs(preset)
        bf16_offload = None
        if offload and preset.get("denoiser_only"):
            import torch
            bf16_offload = {k: (torch.bfloat16 if k.endswith("_dtype") and v != "disk" else v)
                            for k, v in offload.items()}
        configs = []
        for comp in entry.get("components", []):
            kw: dict[str, Any] = {"model_id": comp.get("model_id", entry["model_id"]),
                                  "origin_file_pattern": comp["pattern"]}
            if offload:
                is_denoiser = comp.get("denoiser")
                if is_denoiser is None:
                    is_denoiser = any(m in comp["pattern"].lower() for m in DENOISER_MARKERS)
                kw.update(offload if (bf16_offload is None or is_denoiser) else bf16_offload)
            configs.append(ModelConfig(**kw))
        return configs

    def _vram_limit(self, buffer_gb: float) -> float | None:
        """GB of weights DiffSynth may keep resident.

        DiffSynth compares this against device-wide used memory (total − free),
        which already counts other processes and this server's CLAP model. So it
        is total − buffer, not free − buffer. FUK learned that subtracting other
        processes as well counted them twice. The buffer has to cover the
        largest single activation; audio-only token counts are tiny, but the
        Gemma text encoder's activations are not.
        """
        import torch

        if not torch.cuda.is_available():
            return None
        _, total = torch.cuda.mem_get_info()
        return max(total / 1024 ** 3 - buffer_gb, 4.0)

    def get_pipeline(self, model_key: str, preset: str | None = None):
        with self.lock:
            preset_name = self.resolve_preset(preset)
            key = f"{model_key}:{preset_name}"
            if key in self.pipelines:
                self.pipelines[key] = self.pipelines.pop(key)   # mark most recent
                return self.pipelines[key]

            entry = self.entry(model_key)
            self._setup_env()
            PipelineCls, ModelConfig = self.pipeline_class(entry["pipeline"])

            # The same model under another preset is pure waste; then LRU down to budget.
            for k in [k for k in self.pipelines if k.startswith(f"{model_key}:")]:
                self._evict(k)
            slots = int(self.vram_cfg.get("pipeline_cache_slots", 1))
            if preset_name == "none":
                slots = 1
            while len(self.pipelines) > max(0, slots - 1):
                self._evict(next(iter(self.pipelines)))
            self._free_memory()

            kwargs: dict[str, Any] = {
                "torch_dtype": _bf16(),
                "device": "cuda",
                "model_configs": self.build_model_configs(entry, preset_name, ModelConfig),
            }
            # tokenizer/processor are FUK's names; extra_configs covers pipelines
            # with other from_pretrained kwargs (ACE-Step: text_tokenizer_config,
            # silence_latent_config). Unknown kwargs are filtered out below.
            extras = {f"{k}_config": entry[k] for k in ("tokenizer", "processor") if entry.get(k)}
            extras.update(entry.get("extra_configs", {}))
            for name, spec in extras.items():
                kwargs[name] = ModelConfig(model_id=spec.get("model_id", entry["model_id"]),
                                           origin_file_pattern=spec["pattern"])
            if self.presets()[preset_name].get("config"):
                buffer = float(self.presets()[preset_name].get(
                    "buffer_gb", self.vram_cfg.get("buffer_gb", 6)))
                limit = self._vram_limit(buffer)
                if limit is not None:
                    kwargs["vram_limit"] = limit
                    self.log(f"VRAM limit {limit:.1f} GB (buffer {buffer} GB)")
            valid = inspect.signature(PipelineCls.from_pretrained).parameters
            kwargs = {k: v for k, v in kwargs.items() if k in valid}

            self.log(f"Loading {model_key} ({entry['model_id']}, preset {preset_name}, "
                     f"{len(kwargs['model_configs'])} components)…")
            t0 = time.perf_counter()
            pipe = PipelineCls.from_pretrained(**kwargs)
            self.log(f"Loaded {model_key} in {time.perf_counter() - t0:.1f}s", "success")
            self.pipelines[key] = pipe
            return pipe

    # ------------------------------------------------------------------ memory
    def _evict(self, key: str) -> None:
        self.log(f"Evicting pipeline {key}")
        self.pipelines.pop(key, None)

    def _free_memory(self) -> None:
        gc.collect()
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass

    def unload_all(self) -> list[str]:
        with self.lock:
            keys = list(self.pipelines)
            for k in keys:
                self._evict(k)
            self._free_memory()
            return keys

    def loaded(self) -> list[str]:
        return list(self.pipelines)

    def on_gpu(self) -> list[str]:
        """Those kept whole on the GPU (preset "none": ACE-Step)."""
        return [k for k, p in list(self.pipelines.items())
                if not getattr(p, "vram_management_enabled", False)]

    def free_gpu(self) -> None:
        """Pipelines off the GPU: offloaded ones go back to RAM and stay cached
        there; one kept whole on the GPU is dropped."""
        with self.lock:
            for k in self.on_gpu():
                self._evict(k)
            for pipe in self.pipelines.values():
                self.release_pipeline_vram(pipe, log=self.log)

    @staticmethod
    def release_pipeline_vram(pipe, log=print) -> None:
        """Demote weights an aborted run left on the GPU.

        Ported from FUK. Under offload presets DiffSynth promotes layers to the
        GPU as it denoises, and only the load_models_to_device([]) at the end of
        __call__ undoes that. A cancel or an OOM raises past it, so every later
        run would start that much VRAM down. empty_cache can't fix it: these are
        live parameters, not allocator cache.
        """
        if pipe is None or not getattr(pipe, "vram_management_enabled", False):
            return
        try:
            pipe.load_models_to_device([])
        except Exception as e:  # noqa: BLE001 - already on a failure path
            log(f"Could not offload pipeline weights after abort: {e}", "warning")


def _bf16():
    import torch
    return torch.bfloat16
