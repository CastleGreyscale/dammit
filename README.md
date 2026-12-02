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
- **Diffusion** (M2): a UI over DiffSynth-Studio's audio pipelines (LTX-2.5
  audio-only and retake, ACE-Step, and others).

## Status

| Milestone | What | State |
|---|---|---|
| M0 | Scaffold: setup/start scripts, server, jobs + SSE, React shell | done |
| M1 | Indexing + search: scanner, BWF/iXML/UCS metadata, CLAP embeddings, Library tab | done |
| M2 | DiffSynth audio engines (Generate tab) | planned |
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

## Config

Everything lives in `dammit/config/defaults.json`. On a development machine this is a symlink into the private `dammitData` repo. Keys starting with `_` are comments.

| Key | Meaning |
|---|---|
| `library_roots` | `[{path, label}]`. Also editable from the UI. |
| `index_dir` | Catalog DB, embedding shards and waveform cache. Default `dammit/ui/data/index`. Use fast local storage. |
| `index.scan_workers` | Threads for metadata parsing (I/O bound). Raise it for NAS roots. |
| `embed.*` | CLAP model, window/hop (10 s / 5 s), max windows per file, batch size, decode workers. |

## Development

```bash
./venv/bin/pytest          # no GPU or network needed
./venv/bin/ruff check dammit tests
```

See [CLAUDE.md](CLAUDE.md) for conventions and [docs/INDEXING.md](docs/INDEXING.md) for how the index works.
