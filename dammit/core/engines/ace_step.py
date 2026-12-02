"""ACE-Step 1.5 runner: text-to-music, cover, and repaint.

ACE-Step is a music model: a ~2B DiT on a 48 kHz stereo waveform VAE, with a
Qwen3-Embedding-0.6B text encoder. Prompts are captions, and lyrics use
section tags ("[Verse]", "[Chorus]"). "[Instrumental]" means no vocals. BPM,
key, time signature and vocal language are conditioning inputs too.

Measured on an RTX 4090: the whole model fits on the GPU (5.9 GB resident,
7.8 GB peak), so the "none" preset is right and nothing streams. Turbo (8
steps) loads in about 2 s and makes 30 s of music in 1.3 s. Base repaint at 50
steps takes 5.4 s for a 30 s clip.

Two entries share this runner: turbo for fast text-to-music, base for cover
and repaint. Upstream uses base for both of those; turbo is distilled for
text-to-music.

Gain. The pipeline normalises every output to −1 dBFS peak
(``vae_output_to_audio``). After a repaint that adds a loud brass stab, the
untouched spans came back with waveform correlation 0.997 against the source
but at 0.36× its level. So repaint fits a least-squares gain on the kept spans
before splicing the original back. The VAE itself is nearly sample-faithful (a
click train lands 3–4 samples late; correlation 0.93), so unlike LTX no lead
correction is needed.
"""

from __future__ import annotations

import math
import time
from typing import Any

import numpy as np

from dammit.core.engines.ltx2_audio import (
    XFADE_S,
    clean_regions,
    match_input,
    region_gain,
    splice,
)
from dammit.core.engines.runner_base import AudioRunner, GenResult
from dammit.core.task import TaskContext

SR = 48000
MIN_SECONDS = 5.0


def fit_gain(generated: np.ndarray, original: np.ndarray, keep: np.ndarray) -> float:
    """Least-squares g so that g·generated ≈ original where keep == 1.

    Falls back to an RMS ratio when the kept span is too short or silent.
    The result is clamped to ±24 dB, so a degenerate fit can't blow up the take.
    """
    w = keep[None, :]
    num = float((generated * original * w).sum())
    den = float((generated * generated * w).sum())
    if keep.sum() < SR * 0.2 or den < 1e-9 or num <= 0:
        ro = float(np.sqrt((original ** 2).mean()))
        rg = float(np.sqrt((generated ** 2).mean()))
        g = ro / rg if rg > 1e-9 else 1.0
    else:
        g = num / den
    return float(np.clip(g, 10 ** (-24 / 20), 10 ** (24 / 20)))


class AceStepRunner(AudioRunner):
    family = "ace_step"
    modes = ("t2m", "cover", "repaint")

    def generate(self, model_key: str, entry: dict[str, Any], params: dict[str, Any],
                 ctx: TaskContext, input_audio=None) -> GenResult:
        import torch

        defaults = entry.get("defaults", {})
        modes = tuple(entry.get("modes", self.modes))
        mode = params.get("mode") or modes[0]
        if mode not in modes:
            raise ValueError(f"{model_key} has no mode '{mode}' (modes: {', '.join(modes)})")
        prompt = (params.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("A prompt (caption) is required")
        max_s = float(entry.get("max_seconds", 240))
        lyrics = params.get("lyrics")
        if lyrics is None or not str(lyrics).strip():
            lyrics = defaults.get("lyrics", "[Instrumental]")
        steps = int(params.get("steps") or defaults.get("steps", 8))
        cfg_scale = float(params.get("cfg_scale") or defaults.get("cfg_scale", 1.0))
        shift = float(params.get("shift") or defaults.get("shift", 3.0))
        seed = self.pick_seed(params.get("seed"))
        bpm = params.get("bpm") or defaults.get("bpm")
        call: dict[str, Any] = {
            "prompt": prompt, "lyrics": lyrics, "task_type": "text2music",
            "num_inference_steps": steps, "cfg_scale": cfg_scale, "shift": shift, "seed": seed,
            "bpm": int(bpm) if bpm else None,
            "keyscale": params.get("keyscale") or defaults.get("keyscale") or None,
            "timesignature": str(params.get("timesignature") or defaults.get("timesignature") or "4"),
            "vocal_language": params.get("vocal_language") or defaults.get("vocal_language", "unknown"),
        }
        regions: list[tuple[float, float]] = []
        resolved: dict[str, Any] = {}
        if mode == "t2m":
            duration = float(params.get("duration") or defaults.get("duration", 30))
            duration = min(max(duration, MIN_SECONDS), max_s)
            call["duration"] = int(math.ceil(duration))
        else:
            if input_audio is None:
                raise ValueError(f"Mode '{mode}' needs an input sound")
            duration = input_audio.duration
            src = match_input(input_audio.samples, int(input_audio.sample_rate), SR, 2,
                              int(round(duration * SR)))
            call["src_audio"] = torch.from_numpy(src)
            call["duration"] = int(math.ceil(duration))
            if mode == "cover":
                call["task_type"] = "cover"
                cover = float(params.get("cover_strength") or defaults.get("cover_strength", 0.5))
                noise = float(params.get("strength") or defaults.get("strength", 0.9))
                call["audio_cover_strength"] = min(max(cover, 0.0), 1.0)
                call["denoising_strength"] = min(max(noise, 0.05), 1.0)
                resolved.update(cover_strength=call["audio_cover_strength"],
                                strength=call["denoising_strength"])
            else:
                regions = clean_regions(params.get("regions"), duration)
                if not regions:
                    raise ValueError("Repaint needs at least one region")
                call["task_type"] = "repaint"
                call["repainting_ranges"] = regions
                call["repainting_strength"] = float(params.get("strength") or 1.0)
                resolved["strength"] = call["repainting_strength"]

        keep_original = mode == "repaint" and bool(params.get("keep_original", True))
        resolved.update({
            "mode": mode, "prompt": prompt, "lyrics": lyrics, "seed": seed, "steps": steps,
            "cfg_scale": cfg_scale, "shift": shift, "duration": round(duration, 4),
            "bpm": call["bpm"], "keyscale": call["keyscale"], "timesignature": call["timesignature"],
            "vocal_language": call["vocal_language"], "regions": regions or None,
            "keep_original": keep_original if mode == "repaint" else None,
            "vram_preset": self.backend.resolve_preset(params.get("vram_preset")
                                                       or entry.get("vram_preset")),
        })
        self.log(ctx, f"{mode}: {prompt[:80]!r} seed={seed} steps={steps} cfg={cfg_scale} "
                      f"duration={duration:.1f}s" + (f" regions={regions}" if regions else ""))

        timings: dict[str, float] = {}
        ctx.set_phase(f"loading {model_key}")
        t0 = time.perf_counter()
        pipe = self.backend.get_pipeline(model_key, params.get("vram_preset") or entry.get("vram_preset"))
        timings["load"] = round(time.perf_counter() - t0, 2)
        ctx.check_cancel()
        cleanup = self.install_step_hook(pipe, ctx, steps)
        ctx.progress(0, steps, "encoding prompt")
        try:
            t0 = time.perf_counter()
            with torch.inference_mode():
                audio = pipe(**call)
            timings["generate"] = round(time.perf_counter() - t0, 2)
        except BaseException:
            self.backend.release_pipeline_vram(pipe, log=lambda m, lvl="warning": ctx.log(m, lvl))
            raise
        finally:
            cleanup()

        sr = int(getattr(getattr(pipe, "vae", None), "sampling_rate", 0) or SR)
        samples = audio.detach().float().cpu().numpy()
        if samples.ndim == 1:
            samples = samples[None, :]
        if input_audio is not None:
            n = int(round(duration * sr))
            out = np.zeros((samples.shape[0], n), np.float32)
            m = min(n, samples.shape[1])
            out[:, :m] = samples[:, :m]
            samples = out
            if keep_original:
                orig = match_input(input_audio.samples, int(input_audio.sample_rate), sr,
                                   samples.shape[0], n)
                gain = region_gain(regions, sr, n, XFADE_S)
                g = fit_gain(samples, orig, (gain == 0).astype(np.float32))
                samples = splice(orig, samples * g, gain)
                resolved["fitted_gain_db"] = round(20 * math.log10(g), 2)
        self.log(ctx, f"done in {timings['generate']:.1f}s → {samples.shape[1] / sr:.1f}s "
                      f"{samples.shape[0]}ch @ {sr} Hz", "success")
        return GenResult(audio=samples, sample_rate=sr, params=resolved, timings=timings)
