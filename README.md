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

## Install

**Linux**

```bash
curl -LsSf https://github.com/CastleGreyscale/dammit/releases/latest/download/install.sh | sh
```

**Windows** (PowerShell; no admin, no WSL)

```powershell
irm https://github.com/CastleGreyscale/dammit/releases/latest/download/install.ps1 | iex
```

The installer brings its own Python (via [uv](https://docs.astral.sh/uv/)), picks the CUDA 13.2 or 12.6 PyTorch build from your NVIDIA driver, and adds a `dammit` command plus a menu / Start Menu entry. Then `dammit setup` asks where model weights go. If FUK is installed, it offers FUK's models folder, so shared weights are never downloaded twice. Re-running the installer updates DAMMIT, or run `dammit update`.

```bash
dammit run                    # start: http://127.0.0.1:8001
dammit models get clap        # CLAP (under 1 GB): Sound search and embedding
dammit models get demucs      # dialogue separation for Match (84 MB)
dammit models list            # everything else, with sizes and licences
dammit doctor                 # checks every layer and says how to fix what's wrong
```

- DAMMIT runs on port 8001 and FUK on 8000, so both can run at once.
- `dammit run --lan` exposes DAMMIT on your network. There is no login, so anyone who can reach it can play your library.
- Match finds FUK's generations on its own: FUK records its output folder in the shared `cuss.toml` (`~/.config/cuss/`, `%APPDATA%\cuss\`).
- Windows notes: [docs/WINDOWS.md](docs/WINDOWS.md).

### From a git checkout (contributors)

```bash
./setup.sh      # uv, pinned vendor trees (DiffSynth, cuss), the locked environment, configs, frontend
./start.sh      # = venv/bin/dammit dev: backend :8001 + Vite :3001 with hot reload
```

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

Inputs can be a dropped file, a Library sound (the **Generate** button in its detail panel), or an earlier generation (**Use as input**). Every take is saved in DAMMIT's data folder under `generations/<id>/` as a float WAV plus `metadata.json`, which holds every setting, the seed and the input. **Reuse settings** reloads them into the form. You can drag a take out to a DAW.

## Config

Everything lives in `defaults.json` in DAMMIT's config folder (`dammit config show` prints where: `~/.config/cuss/dammit/` on Linux, `%APPDATA%\cuss\dammit\` on Windows; in a git checkout, `dammit/config`). Keys starting with `_` are comments. Edit freely: `dammit config update` merges a new version's settings in and keeps your changes.

| Key | Meaning |
|---|---|
| `library_roots` | `[{path, label}]`. Also editable from the UI. |
| `index_dir` | Catalog DB, embedding shards and waveform cache. Default `<data folder>/index`. Use fast local storage. |
| `index.scan_workers` | Threads for metadata parsing (I/O bound). Raise it for NAS roots. |
| `embed.*` | CLAP model, window/hop (10 s / 5 s), max windows per file, batch size, decode workers. |
| `search.*` | Result limit, RRF k, CLAP text template and long-file penalty. |
| `match.source_roots` | Folders scanned for AV generations to match. Empty (the default) = FUK's cache, found through `cuss.toml`. |
| `match.*` | Candidates per event, swap tail length, generate model and strength, session folder. |
| `generate.outputs_dir` | Where generations go. Default `<data folder>/generations`. |
| `generate.vram.preset` | `low` (CPU offload, bf16; the default), `fp8` (fp8 denoiser weights), `disk`, or `none`. |

`models.json`, beside it, is the diffusion model registry, in the same shape as FUK's. Each entry names its DiffSynth pipeline, its weight files and its DAMMIT runner.

## Development

```bash
venv/bin/pytest                       # no GPU or network needed
venv/bin/ruff check dammit tests install
venv/bin/python tests/smoke_install.py   # setup → run → serve → stop, in temp folders
```

Shared plumbing (paths, `cuss.toml`, doctor, config merge, UI base CSS) lives in [cuss](https://github.com/CastleGreyscale/cuss), pinned in `dammit/vendor_manifest.toml`.

See [CLAUDE.md](CLAUDE.md) for conventions, [docs/INDEXING.md](docs/INDEXING.md) for how the index works , [docs/GENERATE.md](docs/GENERATE.md) for the diffusion side, [docs/MATCHING.md](docs/MATCHING.md) for matching and [docs/MIXING.md](docs/MIXING.md) for mixing and export.
