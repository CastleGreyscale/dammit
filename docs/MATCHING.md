# Matching (M3)

**Status:** implemented (first pass). **Owner:** DAMMIT core.
A living document: amend it in place when the design changes.

## Flow

    source → separate → detect events (+ the bed) → CLAP-match → review → render

| Module | Job |
|---|---|
| `core/match/media.py` | Loads audio/video to 48 kHz float (video through PyAV) and lists AV generations under the source roots: FUK's render folders (its cache and recently opened projects' caches, which FUK publishes in `cuss.toml`) plus any `match.source_roots`. Prefers FUK's `generated.wav` sidecars. Also reads the FUK prompt from `metadata.json`. |
| `core/match/separate.py` | HTDemucs (DiffSynth's copy): vocals → dialogue, drums+bass+other → effects, de-normalised so dialogue + effects = mix. |
| `core/match/events.py` | Energy segmentation with hysteresis, split at strong onsets, onsets pulled back to the attack. |
| `core/match/matcher.py` | CLAP event embeddings → window-level index search, UCS zero-shot hints, text re-match fused with audio similarity. |
| `core/match/render.py` | Swap placement (attack alignment, envelope cross-correlation, RMS level match, ducking) and the bed (crossfade loop, floor level match). |
| `core/match/session.py` | One folder per session: `session.json` plus 48 kHz float stems and renders. |
| `core/match/service.py` | Analyse, decide, re-match, add or delete events, render. Generate mode calls the LTX runner. |
| `ui/match_endpoints.py` | Routes. Analyse and render are GPU jobs; edits are synchronous. |

## From FUK

FUK's **Send to DAMMIT** (on a clip with audio in FUK's history) opens DAMMIT at `/?send=<path>`. The Match tab shows the clip, ready to analyse. DAMMIT only accepts a path that's among the sources it already lists (`GET /api/match/sources/find`), so a client path can't make it read anything else. The mix comes back the other way: with **Also save next to the FUK generation** on (the default), the export writes `generated_dammit.wav` and `.mp4` beside the clip, and FUK's history plays it.

## Decisions per event

| Mode | What render does |
|---|---|
| keep | nothing |
| swap | Places the library sound with its attack on the event's onset, refined ±60 ms by envelope correlation. Level-matched by RMS over the event span (±24 dB), then the user's `gain_db` is added. A natural tail (`tail_s`) and a 120 ms fade-out follow. `replace` ducks the original; `layer` mixes over it. |
| generate | Swap first. Then LTX-2.5 makes a `variation` of the *swapped effects stem*, cropped from 1 s before the event to 2 s after it (at most 20 s). The region is the event span, keep_original is on, and strength defaults to 0.45. The prompt is the library sound's description unless one is given. |
| mute | The event's span is faded out. |

**The bed** is a whole-clip pseudo-event (id −1) that can only be kept or swapped. Its candidates interleave two sources:
- **audio matches:** CLAP on windows spread over the effects stem;
- **prompt matches:** a hybrid search on the generation prompt (FUK's `metadata.json`, or a Generate take's own prompt).

A swapped bed is read from its matched window, crossfade-looped to the clip length and level-matched to the original's floor (the RMS outside all events). `replace` silences the original outside the event spans, so the events, kept or swapped, still sit on top of the new bed.

Every render stays on the source timeline, sample-for-sample. M4 can mux it back onto the video unchanged.

## Measured (RTX 4090, BOOM ONE index)

- **Analysis of a 5 s FUK LTX-2.5 clip:**
  - Separation: 3.8 s.
  - Detection plus CLAP matching: under 1 s once CLAP is loaded (cold start adds about 15 s).
  - Total: about 7 s.
- **Render:** about 0.1 s for swaps and bed. Each generate event adds one LTX variation, about 40 s with the pipeline cached.
- **The two FUK test clips** (both "a rain-soaked city street at night, a lone figure walking away"):
  - Their scratch audio is a quiet bed at −35 dB, with no dialogue (−82 dB on the dialogue stem) and one transient. CLAP hears the bed as soft piano and suspense chords.
  - The best upgrade is the bed. The top prompt-driven candidate was *"Pedestrian Walking In The City At Night 02"* (AMBTown).
- **Text re-match** fuses hybrid rank with audio similarity to the event (RRF). Raw CLAP put *Goat Chew* second for "footsteps wet". Fused, the top 5 were all FEETHmn.

## Known limits

- **Demucs separates music, not film audio.** It splits voice from everything else, and a score in the scratch track lands in "effects". A DnR-trained (dialogue / music / effects) separator would be better; none is packaged yet.
- **Detection is energy-based.** It finds discrete hits on a quieter floor. Dense, continuous material (crowds, traffic) becomes one long event or nothing. In that case, use the bed or draw events by hand (drag on the timeline).
- **Generate is one LTX call per event,** in sequence.
- **No video mux yet** (M4).
