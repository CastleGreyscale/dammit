"""Shared runner plumbing: the per-step hook, param helpers, and the result type.

Runners see a ``TaskContext`` only, never the job record. Cancelling raises
``JobCancelled`` from inside ``pipe.step``, which is the one place every
DiffSynth pipeline passes through once per denoising step.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from dammit.core.task import JobCancelled, TaskContext

MAX_SEED = 2 ** 31 - 1


@dataclass
class GenResult:
    audio: np.ndarray                 # [channels, samples] float32
    sample_rate: int
    params: dict[str, Any] = field(default_factory=dict)   # everything actually used
    timings: dict[str, float] = field(default_factory=dict)


class AudioRunner:
    family = "base"
    modes: tuple[str, ...] = ()

    def __init__(self, backend):
        self.backend = backend

    def log(self, ctx: TaskContext, msg: str, level: str = "info") -> None:
        ctx.log(f"[{self.family}] {msg}", level)

    @staticmethod
    def pick_seed(seed: Any) -> int:
        if seed in (None, "", -1):
            return random.randint(0, MAX_SEED)
        return int(seed) % (MAX_SEED + 1)

    def install_step_hook(self, pipe, ctx: TaskContext, total_steps: int):
        """Wrap pipe.step for cancellation and progress. Returns a cleanup fn.

        Some pipelines call step more than once per denoising step: LTX-2 steps
        its video and audio latents separately. So progress counts distinct
        ``progress_id`` values, not calls.
        """
        original = pipe.step
        seen: set[int] = set()
        total = max(1, int(total_steps))

        def hooked(scheduler, latents, progress_id, *args, **kw):
            if ctx.cancelled():
                raise JobCancelled()
            out = original(scheduler, latents, progress_id, *args, **kw)
            if progress_id not in seen:
                seen.add(progress_id)
                ctx.progress(len(seen), total, f"denoising {len(seen)}/{total}")
            return out

        pipe.step = hooked

        def cleanup():
            # Delete the instance attribute so the class method shows through
            # again. Reassigning the bound method would leave a reference
            # cycle on the cached pipeline (FUK's _capture_latent_hook note).
            try:
                del pipe.step
            except AttributeError:
                pipe.step = original

        return cleanup

    def generate(self, model_key: str, entry: dict[str, Any], params: dict[str, Any],
                 ctx: TaskContext, input_audio=None) -> GenResult:
        raise NotImplementedError
