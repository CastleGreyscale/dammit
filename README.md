# DAMMIT — Diffusion Audio Matching, Mixing & Indexing Toolkit

The audio sibling of [FUK](../fuk). FUK makes the pictures. DAMMIT finds,
matches and builds the sound.

- **Indexing**: catalog a large local SFX library (built for BOOM: 50k–300k
  files, multiple TB). Search it by UCS category, metadata text, a plain
  description ("heavy wooden door slam"), or an example sound.
- **Matching** (M3): take scratch audio from an AV generation (e.g. a FUK
  LTX-2.5 `generated.wav`), split it into sound events, and find the library
  equivalent of each. Then either swap the real sound in, or use it to
  condition a diffusion variation.
- **Mixing** (M4): put the upgraded sounds back into the track or video.
- **Diffusion** (M2): a UI over DiffSynth-Studio's audio pipelines. LTX-2.5
  audio-only is first: text to sound, retake regions, and variations of a sound.

## Status

| Milestone | What | State |
|---|---|---|
| M0 | Scaffold: setup/start scripts, server, jobs + SSE, React shell | done |
| M1 | Indexing + search: scanner, BWF/iXML/UCS metadata, CLAP embeddings, Library tab | done |
| M2 | DiffSynth audio engines (Generate tab): LTX-2.5 text→audio, retake, variation; ACE-Step 1.5 music, cover, repaint | done |
| M3 | Matching (separate → detect → match → swap / generate), Match tab | done (first pass) |
| M4 | Mixing and export: BS.1770 loudness targets, true-peak limiter, dialogue ducking, video mux | done |

## Install and run

```bash
./setup.sh                 # Python 3.12 venv, CUDA torch, DAMMIT, DiffSynth (pinned), configs, frontend
./start.sh                 # backend http://127.0.0.1:8001, UI http://127.0.0.1:3001
```

- The ports are offset from FUK's (8000/3000), so both apps can run at once.
- `./start.sh --lan` exposes DAMMIT on your network. There is no login, so anyone who can reach it can play your library.
- Set `models_root` in `dammit/config/defaults.json`. Pointing it at FUK's `models_root` shares DiffSynth weights between the two apps. CLAP downloads there on first use, or fetch it ahead of time with `./venv/bin/python -m dammit.utils.download_models`.

## Using the Library tab

1. Click **+** in the Library card and add your BOOM folder. You can add several roots, e.g. one per drive.
2. **Scan** reads metadata only and never decodes audio. Re-scanning is cheap and picks up new, changed, moved and deleted files.
3. **Embed** computes CLAP vectors on the GPU. This enables **Sound** and **Hybrid** search, **Similar**, and dropping a clip on the results to search by example.

Keys:
- `/` focuses search.
- `↑`/`↓` select and audition.
- `Space` plays or pauses.
- `Enter` plays from the best-matching point, marked in amber.
- `Esc` stops.
- `L` likes or unlikes the selected sound.
- `S` opens **Save in…**.
- `Delete` removes the sound from the playlist you're viewing.

You can drag a result into a DAW or onto the desktop (Chromium browsers).

### Saving sounds: Liked and playlists

It works like a music app:
- **♥** on a result, or **Like** in its detail panel, adds the sound to **Liked**.
- **Save in…** opens a checklist of Liked and every playlist. Ticking a playlist adds the sound and unticking removes it. Each tick is saved right away. Type a name and press Enter to create a playlist with the sound already in it.
- Dragging a result onto a playlist in the sidebar's **Saved** card also adds it.

Click a playlist to view it in its own order. Liked lists newest first.
- Drag rows to reorder a playlist.
- Typing searches inside the playlist. All search modes and filters work there.
- **Play** with **Play through** on plays the playlist start to finish.
- Each saved sound keeps the point it was auditioned from when you saved it, such as the best-matching window of a semantic search. Playback from the playlist starts at that point.

Playlists live in the catalog and follow files by id, so moving or renaming a sound on disk doesn't break them. A file that has gone missing stays in its playlists, greyed out, as an unavailable track does in a music app. Deleting the catalog deletes the playlists too.

## Using the Match tab

Match upgrades the scratch audio of an AV generation from your library.

1. Pick a FUK generation from the list, or drop any video or audio file, then click **Analyse**.
   - The list shows every `generated.wav` sidecar, and every video with sound, under `match.source_roots`. FUK's cache is the default.
   - DAMMIT separates dialogue from effects, finds the sound events and matches each one against the library.
   - It also treats the whole clip as a **bed** and matches it, using the generation's prompt when there is one.
2. Click an event (or the bed) to see its library candidates.
   - The UCS chips re-match within a category.
   - The text box re-matches by description, re-ranked by how close each result sounds to the event.
   - Drag on the timeline to add an event the detector missed.
3. Choose **Keep**, **Swap** (the library sound, onset-aligned and level-matched), **Generate** (swap, then an LTX-2.5 variation of it in context) or **Mute**, then **Render**.
   - A/B the render against the source.
   - Drag `mix.wav` or `fx.wav` into a DAW.

## Using the Mix tab

1. Pick a match session and choose which render to use. **original** keeps the untouched effects.
2. Set the dialogue and effects gains and mutes, and optionally duck the effects under dialogue.
3. Pick a loudness target: −14 streaming, −16 web, −23 EBU R128, −24 ATSC, or match the source. Set the true-peak ceiling.
4. **Export** writes:
   - `mix.wav` (24-bit), plus the post-fader stems;
   - when the source has picture, the original video with the new track, copied rather than re-encoded (MP4/AAC or MOV/PCM);
   - with **Also save next to the FUK generation** ticked, `generated_dammit.mp4` beside the FUK clip.

## Using the Generate tab

Generate runs DiffSynth's audio models on the GPU, one job at a time. Weights load from `models_root` (FUK's, if shared). The first run loads the model (about 15–30 s); after that each take is about 37 s with the default 30 steps on a 24 GB card.

- **Text → Audio:** describe a sound and pick a length of up to 20 s.
- **Retake:** pick an input sound, then drag across its waveform to mark regions. Only those regions are regenerated. The original audio is spliced back everywhere else.
- **Text → Music / Cover / Repaint** (ACE-Step 1.5): captions with optional lyrics, BPM and key. Turbo makes 30 s of music in about a second; base does cover and repaint.
- **Variation:** pick an input sound and a strength, and get a new take on it. Strength is the share of noise mixed in: about 0.2 stays close to the input, 0.8 and up is mostly new. Draw regions to vary only part of the sound.

Inputs can be a dropped file, a Library sound (the **Generate** button in its detail panel), or an earlier generation (**Use as input**). Every take is saved under `dammit/ui/data/generations/<id>/` as a float WAV plus `metadata.json`, which holds every setting, the seed and the input. **Reuse settings** reloads them into the form. You can drag a take out to a DAW.

## Config

Everything lives in `dammit/config/defaults.json`. On a development machine this is a symlink into the private `dammitData` repo. Keys starting with `_` are comments.

| Key | Meaning |
|---|---|
| `library_roots` | `[{path, label}]`. Also editable from the UI. |
| `index_dir` | Catalog DB, embedding shards and waveform cache. Default `dammit/ui/data/index`. Use fast local storage. |
| `index.scan_workers` | Threads for metadata parsing (I/O bound). Raise it for NAS roots. |
| `embed.*` | CLAP model, window/hop (10 s / 5 s), max windows per file, batch size, decode workers. |
| `search.*` | Result limit, RRF k, CLAP text template and long-file penalty. |
| `match.source_roots` | Folders scanned for AV generations to match. Default: FUK's cache. |
| `match.*` | Candidates per event, swap tail length, generate model and strength, session folder. |
| `generate.outputs_dir` | Where generations go. Default `dammit/ui/data/generations`. |
| `generate.vram.preset` | `low` (CPU offload, bf16; the default), `fp8` (fp8 denoiser weights), `disk`, or `none`. |

`dammit/config/models.json` is the diffusion model registry, in the same shape as FUK's. Each entry names its DiffSynth pipeline, its weight files and its DAMMIT runner.

## Development

```bash
./venv/bin/pytest          # no GPU or network needed
./venv/bin/ruff check dammit tests
```

See [CLAUDE.md](CLAUDE.md) for conventions, [docs/INDEXING.md](docs/INDEXING.md) for how the index works , [docs/GENERATE.md](docs/GENERATE.md) for the diffusion side, [docs/MATCHING.md](docs/MATCHING.md) for matching and [docs/MIXING.md](docs/MIXING.md) for mixing and export.
