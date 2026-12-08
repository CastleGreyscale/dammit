# Mixing and export (M4)

**Status:** implemented. **Owner:** DAMMIT core.
A living document: amend it in place when the design changes.

The Mix tab takes a match session's stems and produces two deliverables:
- a loudness-normalised, peak-limited mix;
- the source video with that mix as its soundtrack.

| Module | Job |
|---|---|
| `core/mix/loudness.py` | BS.1770-4 integrated loudness (K-weighting via torchaudio `lfilter`, 400 ms / 75 % blocks, −70 LUFS absolute and −10 LU relative gates), 4× true peak, and a lookahead peak limiter. |
| `core/mix/mixer.py` | Stem gain and mute → effects ducking under dialogue → sum → loudness gain → limiter, with loudness re-measured after limiting. |
| `core/mix/mux.py` | Copies the video stream (no re-encode) and adds a new AAC (mp4) or PCM (mov) track, trimmed or padded to the picture's length. |
| `core/mix/service.py` | Exports into `<session>/exports/<n>/`: `mix.wav` (24-bit), post-fader stems (float), the video, `export.json`. Optionally `edit.aaf` / `edit.edl`, and a write-back beside a FUK generation. |
| `core/mix/interchange.py` | AAF (embedded audio) and EDL (CMX 3600) of a Match render, for a sound editor. |
| `ui/mix_endpoints.py` | Routes. An export is a job in the session's `match:<id>` slot. |

## Verified

- **Meter:** a full-scale 997 Hz sine in one channel reads **−3.01 LUFS**, in both channels **0.00**, and at −20 dBFS **−20.00**. These are the standard's reference checks, and they're in `tests/test_mix.py`.
- **Limiter:** noise at +6.5 dBTP comes out at exactly −1.00 dBTP. 30 s of audio takes 0.1 s. The loudness of 5 minutes measures in 0.9 s.
- **Loudness after limiting:** a peaky FUK clip (source −33 LUFS) needed +20 dB. The limiter took 6.6 dB off the transients, and the first pass landed at −14.9 against a −14 target. After the re-measure passes it lands at −14.08. EBU R128 (−23.0) and match-source (−32.95) are exact.
- **Mux:**
  - The real FUK h264 1920×1088 mp4 keeps all 121 video packets bit-identical, and its audio is trimmed to the picture's 5.042 s.
  - The PCM round trip has correlation 1.0000.
  - It takes 0.07–0.17 s.

## AAF and EDL for a sound editor

Ticking **AAF for Pro Tools / Resolve** adds `edit.aaf`: the render as an editable session, so an editor can carry on from DAMMIT's edit instead of a flattened stem.

| Track | What |
|---|---|
| Dialogue | The separated dialogue (when the session separated). |
| FX original | The original effects as the render left them: ducked under each replace, muted events faded out. |
| Bed | The swapped bed, crossfade-looped and levelled. |
| Swaps 1…n | One clip per library sound at its placed position and level, with up to 1 s of handles either side. Overlapping sounds go to more tracks. |
| Generated | LTX-2.5 takes, each replacing everything under it. |

- **Format:** audio is embedded (24-bit 48 kHz), one mono channel per AAF track (the Avid layout: a stereo clip is a left and a right track), on a 48 kHz timeline, so positions are sample-accurate.
- **Levels:** the tracks are at the render's levels, before this tab's stem gains, ducking and loudness. The AAF is the edit; the editor does the mix.
- **Accuracy:** played together, the tracks sum to the render. The library sounds are rebuilt from their placements with the render's own reads. On a real session with 96 kHz BOOM files they matched to −108 dBFS.

**EDL cut list** adds `edit.edl`: a CMX 3600 list of the library sounds (A, A2) and the bed (A3) at the source video's frame rate. Each event names the original library file in the standard `FROM CLIP NAME` / `SOURCE FILE` comments, for relinking.
- Positions round to frames.
- Levels, fades, handles and generated takes are only in the AAF.
- A CMX audio EDL has room for two overlapping library sounds; more go to the AAF only, with a note.

Renders made before this existed lack the separate stems the AAF needs. Render again in Match, then export.

## Write-back

**Also save next to the FUK generation** writes `<stem>_dammit.wav` and `<stem>_dammit.mp4` beside the source (for example `generated_dammit.mp4`). It never overwrites FUK's own files, and it is off by default.

## Not yet

- 5.1 and other multichannel exports: everything is stereo.
