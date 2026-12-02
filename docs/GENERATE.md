# Generate (M2)

**Status:** LTX-2.5 audio implemented. **Owner:** DAMMIT core.
A living document: amend it in place when the design changes.

## Pieces

| Module | Job |
|---|---|
| `core/engines/registry.py` | Reads `models.json` and checks which weight files are on disk. Never imports DiffSynth. |
| `core/engines/diffsynth_backend.py` | A trimmed port of FUK's backend: registry → `from_pretrained`, VRAM presets, LRU pipeline cache, vram_limit, abort recovery. |
| `core/engines/runner_base.py` | The per-step hook (cancel + progress), seed handling, `GenResult`. |
| `core/engines/ltx2_audio.py` | LTX-2.5 `audio_only`: t2a, retake, variation. Owns padding, alignment, splicing and the strength→sigma mapping. |
| `core/engines/inputs.py` | Resolves input sounds (library id, generation id, upload token) and crops them. |
| `core/engines/generations.py` | One folder per take: `audio.wav` (float32, unclipped) + `metadata.json`. |
| `core/engines/service.py` | Request → runner → saved generation. |
| `ui/generate_endpoints.py` | Routes. A generation is a `gpu=True` job in the `generate` exclusive slot. |

## LTX-2.5 audio-only

- Only four components load: the Gemma-4 text encoder, the post-modules, the 22B DiT and the audio VAE/vocoder. The video VAE and upscaler aren't needed.
- **Output:** 48 kHz stereo, at the vocoder's `output_sampling_rate`.
- **Length:** num_frames is snapped to 8n+1 at 24 fps, which sets the audio length (121 frames → 5.01 s). The cap is 20 s (`max_seconds`).
- **Measured** on an RTX 4090 with the `low` preset (bf16 CPU offload, vram_limit 18 GB):
  - Cold load: 27 s. Warm load from the page cache: 10–14 s.
  - Generation: about 37 s for 30 steps, whether the clip is 4 s, 5.5 s or 8 s. Weight streaming dominates; the audio token count barely matters.
  - Peak VRAM: 17.6 GB.

### Timing: the vocoder's lead

The audio VAE + vocoder round trip is not sample-faithful, and it is not aligned with its input.
- **Phase.** Phase is resynthesised: a "kept" retake span had the right envelope, but waveform correlation with the input was about −0.16.
- **Offset.** It comes back early by a fixed **1054 samples (22.0 ms)**. A 2 kHz click train through encode → decode → vocoder, at 3 s, 5.55 s and 8 s, put every click at exactly −1053…−1055 samples. The output also loses about that much from the front.
- **Length.** Output length is `(4·latent_frames − 3) · 480` samples.

So for retake and variation the runner does three things:
1. **Pad** the input with 0.25 s of silence on each side (`PAD_S`). BOOM files start right on the transient, and 22 ms of lead would otherwise cut the onset.
2. **Re-align** the output: shift it by `output_lead_s`, trim the pad, and cut it to the input's length. Outputs then sit on the input's timeline, which M3 needs to drop takes back by onset.
3. **Splice** (`keep_original`, on by default whenever there are regions): outside the regions the original samples come back, joined with 30 ms equal-power crossfades placed inside the region edges. Equal-power, because generated and original audio are uncorrelated in phase.

### Variation strength

Upstream has no audio-to-audio mode. `retake_audio` starts the regenerated span from pure noise. Passing `denoising_strength < 1` only shortens the schedule; it still starts from noise. `_VariationInit` is inserted after the input-audio embedder for that one call, and replaces the starting latents with `add_noise(input, noise, t0)`.

LTX-2's schedule is shifted hard toward 1, with shift e^2.05 at its default sequence length. On a BOOM door slam (DOORWood, 5.55 s), CLAP similarity of the output to the source against raw denoising_strength was:

| raw strength | start sigma | CLAP cos to source |
|---|---|---|
| 0.3 | 0.78 | 0.75 |
| 0.6 | 0.92 | 0.67 |
| 0.9 | 0.98 | 0.68 |
| (text→audio, same prompt) | 1.0 | 0.50 |

Everything above raw 0.5 is effectively noise. So DAMMIT's `strength` *is* the starting sigma. `denoise_for_sigma` bisects the real schedule for the matching denoising_strength, and both values are saved with each take.

After the changes, same door, seed 11, 30 steps:

| take | start sigma | CLAP cos to source | timing offset vs input | waveform corr, kept 0–2.3 s |
|---|---|---|---|---|
| retake 2.5–5.55 s | — | 0.836 | 0 ms | **1.000** (spliced original) |
| variation 0.2 | 0.20 | 0.885 | −2 ms | — |
| variation 0.4 | 0.40 | 0.871 | 0 ms | — |
| variation 0.6 | 0.60 | 0.859 | +1 ms | — |
| variation 0.8 | 0.80 | 0.689 | −2 ms | — |
| variation 1.0 | 1.00 | 0.764 | (a new sound) | — |

Every output is exactly the input's length (266,591 samples). Strength now behaves as a smooth control up to about 0.6, and drops off between 0.6 and 0.8. That makes 0.8 and above "new sound, same prompt" territory, and 0.6 is a sensible default.

## Adding a model family

1. Add an entry to `models.json` with `runner`, `modes`, `max_seconds` and `defaults`, plus FUK's `components`/`tokenizer` shape.
2. If it needs a new DiffSynth pipeline, add it to `diffsynth_backend.PIPELINES`.
3. Write a runner (subclass `AudioRunner`) and register it in `service._runner_classes`.
4. Test it with a fake pipeline, as `tests/test_generate.py` does for LTX.

Candidates already in the vendored DiffSynth are ACE-Step 1.5 (music, cover, repaint), DiffSynth-Music, MiniMax-Music3 and MiniMax-H3 Ref2VA (audio reference). None of their weights are downloaded yet.
