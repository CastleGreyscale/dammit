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
| M2 | DiffSynth audio engines (Generate tab): LTX-2.5 text→audio, retake, variation | done (LTX-2.5); more families to come |
| M3 | Matching (separate → detect → match → swap / condition) | planned |
| M4 | Mixing and export | planned |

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

You can drag a result into a DAW or onto the desktop (Chromium browsers).

## Using the Generate tab

Generate runs DiffSynth's audio models on the GPU, one job at a time. Weights load from `models_root` (FUK's, if shared). The first run loads the model (about 15–30 s); after that each take is about 37 s with the default 30 steps on a 24 GB card.

- **Text → Audio:** describe a sound and pick a length of up to 20 s.
- **Retake:** pick an input sound, then drag across its waveform to mark regions. Only those regions are regenerated. The original audio is spliced back everywhere else.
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
| `generate.outputs_dir` | Where generations go. Default `dammit/ui/data/generations`. |
| `generate.vram.preset` | `low` (CPU offload, bf16; the default), `fp8` (fp8 denoiser weights), `disk`, or `none`. |

`dammit/config/models.json` is the diffusion model registry, in the same shape as FUK's. Each entry names its DiffSynth pipeline, its weight files and its DAMMIT runner.

## Development

```bash
./venv/bin/pytest          # no GPU or network needed
./venv/bin/ruff check dammit tests
```

See [CLAUDE.md](CLAUDE.md) for conventions, [docs/INDEXING.md](docs/INDEXING.md) for how the index works and [docs/GENERATE.md](docs/GENERATE.md) for the diffusion side.
