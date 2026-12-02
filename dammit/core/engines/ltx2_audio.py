"""LTX-2.5 audio runner: text-to-audio, retake, and variation.

LTX-2.5 is FUK's 22B audio-video model. With ``audio_only=True`` DiffSynth
skips the video latents entirely, so only the text encoder, the DiT and the
audio VAE/vocoder load. The video VAE and upscaler are left out of the
registry entry for that reason.

Measured on an RTX 4090 with the ``low`` preset (bf16 CPU offload, vram_limit
18 GB): load 27 s, then about 37 s for 30 steps at either 5 s or 8 s of
audio. Weight streaming dominates; the audio token count barely matters.
VRAM peaks at 17.6 GB. Output is 48 kHz stereo, at the vocoder's
``output_sampling_rate``.

Modes:
- ``t2a``: prompt → audio of ``duration`` seconds.
- ``retake``: regenerate ``regions`` ([start, end] s, relative to the
  cropped input) and keep the rest. This is upstream's retake_audio. Kept
  spans are pinned to the input's clean latents at timestep 0 (model_fn), and
  their trajectory is steered back to it (BasePipeline.step's inpaint branch).
- ``variation``: re-noise the input part-way and denoise it again
  (SDEdit-style), across the whole clip or only inside ``regions``. Upstream
  has no audio-to-audio mode. Its retake initialises the regenerated span from
  pure noise, and passing denoising_strength < 1 alone just runs a shorter
  schedule from noise. So ``_VariationInit`` swaps in noised input latents
  after the input embedder has run. This is the "generate" half of M3's
  swap-or-generate: a BOOM match goes in, and a related but new sound comes
  out.

Strength. LTX-2's schedule shifts sigmas hard toward 1 (shift = e^2.05 at
its default sequence length). DiffSynth's raw denoising_strength 0.5
therefore starts at sigma 0.89, and anything above about 0.5 is almost pure
noise. On a BOOM door slam, CLAP similarity to the source measured 0.75 at
raw strength 0.3, then 0.67 at 0.6 and 0.68 at 0.9. So ``strength`` here *is*
the starting sigma: the fraction of noise mixed into the input.
``denoise_for_sigma`` inverts the schedule numerically, and both numbers are
saved with the generation.

Timing. The audio VAE + vocoder round trip does not preserve phase: a "kept"
retake span comes back with the right envelope but waveform correlation
≈ 0. It also comes back early. A click train through encode → decode →
vocoder lands every click exactly 1054 samples (22.0 ms at 48 kHz) early, at
3 s, 5.55 s and 8 s alike. The output also drops that much off the front.
So the runner:
1. pads the input with ``PAD_S`` of silence each side, so the 22 ms lead
   never eats a tight onset (BOOM files start on the transient);
2. shifts the output back by ``output_lead_s`` (registry, default 22 ms) and
   trims the pad, so the result lines up sample-for-sample with the input
   timeline. M3 needs this to drop takes back at the right onset;
3. for retake (and region-limited variation, ``keep_original``), splices the
   original audio back outside the regions with equal-power crossfades. Kept
   audio is then the original samples, not a vocoder resynthesis of them.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from dammit.core.engines.runner_base import AudioRunner, GenResult
from dammit.core.task import TaskContext

FPS = 24                     # LTX's latent clock; audio length derives from frames / fps
FRAME_FACTOR = 8             # num_frames must be 8n + 1
MIN_FRAMES = 9
PAD_S = 0.25                 # silence added around inputs (see "Timing" above)
OUTPUT_LEAD_S = 1054 / 48000  # measured vocoder lead; overridable per entry
XFADE_S = 0.03               # equal-power crossfade at region edges when splicing


def frames_for(seconds: float) -> int:
    """Smallest 8n+1 frame count covering ``seconds`` at 24 fps."""
    n = int(np.ceil(max(seconds, 0.0) * FPS))
    n = max(MIN_FRAMES, n)
    return ((n - 1 + FRAME_FACTOR - 1) // FRAME_FACTOR) * FRAME_FACTOR + 1


def clean_regions(regions: Any, duration: float) -> list[tuple[float, float]]:
    """Clamp to [0, duration], drop empties, sort and merge overlaps."""
    out: list[list[float]] = []
    for r in regions or []:
        try:
            s, e = float(r[0]), float(r[1])
        except (TypeError, ValueError, IndexError):
            continue
        s, e = max(0.0, min(s, e)), min(duration, max(s, e))
        if e - s > 1e-3:
            out.append([s, e])
    out.sort()
    merged: list[list[float]] = []
    for s, e in out:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(round(s, 4), round(e, 4)) for s, e in merged]


def ltx_start_sigma(steps: int, denoising_strength: float) -> float:
    """First sigma of LTX-2's schedule for a raw denoising_strength."""
    from diffsynth.diffusion.flow_match import FlowMatchScheduler

    sigmas, _ = FlowMatchScheduler.set_timesteps_ltx2(num_inference_steps=steps,
                                                      denoising_strength=denoising_strength)
    return float(sigmas[0])


def denoise_for_sigma(target: float, steps: int, sigma_fn=ltx_start_sigma) -> float:
    """The denoising_strength whose schedule starts at sigma ``target`` (bisection).

    The schedule is monotonic in denoising_strength, and 40 halvings is far
    below anything audible.
    """
    target = min(max(float(target), 0.0), 1.0)
    if target >= sigma_fn(steps, 1.0):
        return 1.0
    lo, hi = 1e-4, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2
        if sigma_fn(steps, mid) < target:
            lo = mid
        else:
            hi = mid
    return hi


def align_output(out: np.ndarray, sr: int, pad_s: float, lead_s: float, n_target: int) -> np.ndarray:
    """Put a padded-input generation back on the unpadded input's timeline.

    Output sample t corresponds to padded-input time t + lead, which is
    original time t + lead − pad. So the original's sample i is output sample
    i + pad − lead.
    """
    offset = int(round(pad_s * sr)) - int(round(lead_s * sr))
    ch = out.shape[0]
    aligned = np.zeros((ch, n_target), dtype=np.float32)
    src0 = max(0, offset)
    dst0 = max(0, -offset)
    n = min(n_target - dst0, out.shape[1] - src0)
    if n > 0:
        aligned[:, dst0:dst0 + n] = out[:, src0:src0 + n]
    return aligned


def match_input(samples: np.ndarray, in_sr: int, sr: int, channels: int, n_target: int) -> np.ndarray:
    """The input resampled to ``sr`` with ``channels`` channels and exactly n_target samples."""
    import torch
    import torchaudio

    x = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32))
    if in_sr != sr:
        x = torchaudio.functional.resample(x, in_sr, sr)
    x = x.numpy()
    if x.shape[0] != channels:
        mono = x.mean(axis=0, keepdims=True)
        x = np.repeat(mono, channels, axis=0)
    out = np.zeros((channels, n_target), dtype=np.float32)
    n = min(n_target, x.shape[1])
    out[:, :n] = x[:, :n]
    return out


def region_gain(regions: list[tuple[float, float]], sr: int, n: int, xfade_s: float) -> np.ndarray:
    """Per-sample 0..1: 1 inside regions, with a ramp of xfade_s just inside each edge.

    Ramps sit inside the regions, so everything outside one stays exactly the
    original. File edges get no ramp.
    """
    m = np.zeros(n, dtype=np.float32)
    ramp = max(1, int(round(xfade_s * sr)))
    for s, e in regions:
        a, b = int(round(s * sr)), min(n, int(round(e * sr)))
        if b <= a:
            continue
        m[a:b] = 1.0
        r = min(ramp, (b - a) // 2)
        if r > 0 and a > 0:
            m[a:a + r] = np.linspace(0, 1, r, endpoint=False, dtype=np.float32)
        if r > 0 and b < n:
            m[b - r:b] = np.linspace(1, 0, r, endpoint=False, dtype=np.float32)
    return m


def splice(original: np.ndarray, generated: np.ndarray, gain: np.ndarray) -> np.ndarray:
    """Equal-power blend: generated and original are uncorrelated in phase."""
    g = np.sin(gain * np.pi / 2)
    o = np.cos(gain * np.pi / 2)
    return original * o[None, :] + generated * g[None, :]


def _variation_unit():
    from diffsynth.diffusion.base_pipeline import PipelineUnit

    class _VariationInit(PipelineUnit):
        """Start the audio latents from the input noised to the first timestep.

        Runs after LTX2AudioVideoUnit_InputAudioEmbedder, which set
        audio_latents to pure noise. Outside a region mask the value doesn't
        matter: model_fn replaces those positions with the clean input on every
        step.
        """

        def __init__(self):
            super().__init__(take_over=True)

        def process(self, pipe, inputs_shared, inputs_posi, inputs_nega):
            x0 = inputs_shared.get("input_latents_audio")
            noise = inputs_shared.get("audio_noise")
            if x0 is not None and noise is not None:
                t0 = pipe.scheduler.timesteps[0]
                inputs_shared["audio_latents"] = pipe.scheduler.add_noise(
                    x0, noise.to(device=x0.device, dtype=x0.dtype), t0)
            return inputs_shared, inputs_posi, inputs_nega

    return _VariationInit()


class LTX2AudioRunner(AudioRunner):
    family = "ltx2_audio"
    modes = ("t2a", "retake", "variation")
    sigma_fn = staticmethod(ltx_start_sigma)   # tests swap in a fake schedule

    def generate(self, model_key: str, entry: dict[str, Any], params: dict[str, Any],
                 ctx: TaskContext, input_audio=None) -> GenResult:
        import torch

        defaults = entry.get("defaults", {})
        mode = params.get("mode") or "t2a"
        if mode not in self.modes:
            raise ValueError(f"{model_key} has no mode '{mode}' (modes: {', '.join(self.modes)})")
        max_s = float(entry.get("max_seconds", 20))
        prompt = (params.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("A prompt is required")
        negative = params.get("negative_prompt")
        if negative is None:
            negative = defaults.get("negative_prompt", "")
        steps = int(params.get("steps") or defaults.get("steps", 30))
        cfg_scale = float(params.get("cfg_scale") or defaults.get("cfg_scale", 3.0))
        seed = self.pick_seed(params.get("seed"))
        strength = None
        denoise = 1.0
        regions: list[tuple[float, float]] = []
        lead_s = float(entry.get("output_lead_s", OUTPUT_LEAD_S))

        call: dict[str, Any] = {
            "prompt": prompt, "negative_prompt": negative, "seed": seed,
            "num_inference_steps": steps, "cfg_scale": cfg_scale,
            "frame_rate": FPS, "audio_only": True,
        }
        if mode == "t2a":
            duration = min(max(float(params.get("duration") or defaults.get("duration", 5.0)),
                               MIN_FRAMES / FPS), max_s)
            call["num_frames"] = frames_for(duration)
        else:
            if input_audio is None:
                raise ValueError(f"Mode '{mode}' needs an input sound")
            duration = input_audio.duration
            regions = clean_regions(params.get("regions"), duration)
            if mode == "retake":
                if not regions:
                    raise ValueError("Retake needs at least one region to regenerate")
            else:
                strength = float(params.get("strength") or defaults.get("strength", 0.6))
                strength = min(max(strength, 0.05), 1.0)
                denoise = denoise_for_sigma(strength, steps, self.sigma_fn)
                call["denoising_strength"] = denoise
            # Pad so the vocoder's 22 ms lead can't swallow the onset; the model
            # sees regions in padded time. Variation with no regions covers the
            # whole padded clip, so the padding is re-noised too, not pinned to
            # silence.
            sr_in = int(input_audio.sample_rate)
            pad = np.zeros((input_audio.samples.shape[0], int(round(PAD_S * sr_in))), np.float32)
            padded = np.concatenate([pad, input_audio.samples, pad], axis=1)
            if regions:
                model_regions = [(round(a + PAD_S, 4), round(b + PAD_S, 4)) for a, b in regions]
            else:
                model_regions = [(0.0, round(duration + 2 * PAD_S, 4))]
            call["num_frames"] = frames_for(duration + 2 * PAD_S)
            call["retake_audio"] = torch.from_numpy(padded)
            call["audio_sample_rate"] = sr_in
            call["retake_audio_regions"] = model_regions

        keep_original = mode != "t2a" and bool(regions) and bool(params.get("keep_original", True))
        resolved = {
            "mode": mode, "prompt": prompt, "negative_prompt": negative, "seed": seed,
            "steps": steps, "cfg_scale": cfg_scale, "duration": round(duration, 4),
            "num_frames": call["num_frames"], "regions": regions or None,
            "strength": strength, "denoising_strength": round(denoise, 5) if strength else None,
            "keep_original": keep_original if mode != "t2a" else None,
            "vram_preset": self.backend.resolve_preset(params.get("vram_preset")),
        }
        self.log(ctx, f"{mode}: {prompt[:80]!r} seed={seed} steps={steps} cfg={cfg_scale} "
                      f"duration={duration:.2f}s"
                      + (f" regions={regions}" if regions else "")
                      + (f" strength(sigma)={strength} → denoising_strength={denoise:.4f}"
                         if strength else ""))

        timings: dict[str, float] = {}
        ctx.set_phase(f"loading {model_key}")
        t0 = time.perf_counter()
        pipe = self.backend.get_pipeline(model_key, params.get("vram_preset"))
        timings["load"] = round(time.perf_counter() - t0, 2)
        ctx.check_cancel()

        extra_unit = None
        if mode == "variation":
            extra_unit = _variation_unit()
            names = [type(u).__name__ for u in pipe.units]
            pos = names.index("LTX2AudioVideoUnit_InputAudioEmbedder") + 1
            pipe.units.insert(pos, extra_unit)
        cleanup = self.install_step_hook(pipe, ctx, steps)
        ctx.progress(0, steps, "encoding prompt")
        try:
            t0 = time.perf_counter()
            with torch.inference_mode():
                _, audio = pipe(**call)
            timings["generate"] = round(time.perf_counter() - t0, 2)
        except BaseException:
            self.backend.release_pipeline_vram(pipe, log=lambda m, lvl="warning": ctx.log(m, lvl))
            raise
        finally:
            cleanup()
            if extra_unit is not None and extra_unit in pipe.units:
                pipe.units.remove(extra_unit)

        if mode == "variation":
            resolved["start_sigma"] = round(float(pipe.scheduler.sigmas[0]), 4)
        sr = int(getattr(getattr(pipe, "audio_vocoder", None), "output_sampling_rate", 0)
                 or entry.get("sample_rate", 48000))
        samples = audio.detach().float().cpu().numpy()
        if samples.ndim == 1:
            samples = samples[None, :]
        if input_audio is not None:
            n = int(round(duration * sr))
            samples = align_output(samples, sr, PAD_S, lead_s, n)
            if keep_original:
                orig = match_input(input_audio.samples, int(input_audio.sample_rate), sr,
                                   samples.shape[0], n)
                samples = splice(orig, samples, region_gain(regions, sr, n, XFADE_S))
        self.log(ctx, f"done in {timings['generate']:.1f}s → {samples.shape[1] / sr:.2f}s "
                      f"{samples.shape[0]}ch @ {sr} Hz"
                      + (" (original kept outside regions)" if keep_original else ""), "success")
        return GenResult(audio=samples, sample_rate=sr, params=resolved, timings=timings)
