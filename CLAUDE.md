# DAMMIT — working notes for Claude

Diffusion Audio Matching, Mixing & Indexing Toolkit. Sibling of FUK
(`/home/brad/ai/fuk`) and follows its conventions; where this file is silent,
do what FUK does.

## Layout
- `dammit/core/` — no web code. `index/` (catalog, scanner, metadata, ucs,
  fields, embedder, embed_job, vectors, search, playlists, export), `engines/` (M2: registry,
  diffsynth_backend, runner_base, `<family>.py` runners, generations store,
  inputs, service), `match/` (M3: media, separate, events, matcher, render,
  session, describe, service), `mix/` (M4: loudness, mixer, mux, service), `audio_io.py`,
  `config.py`, `task.py`.
- `dammit/ui/` — FastAPI server **and** the React app (same as FUK).
  `dammit_web_server.py` (core routes), `jobs.py` (job records/SSE/capture),
  `*_endpoints.py` feature routes, `src/` React.
- `dammit/cli/` — the `dammit` command (setup, run, dev, doctor, models,
  config, update, vendor), FUK's shape. `vendor.py` is stdlib-only (it fetches
  cuss, so it runs before cuss exists; a test enforces it).
- `dammit/paths.py` — every folder, resolved through cuss (env > cuss.toml >
  legacy in-repo > platform default). On a dev machine `dammit/config` →
  `/home/brad/ai/dammitData/configs` and `dammit/ui/data` →
  `/home/brad/ai/dammitData/data` (private repo, like fukData) win as legacy.
- `dammit/config_templates/` — shipped `defaults.json` / `models.json`.
  `dammit setup` creates live configs from them; `dammit config update` merges
  a new version in three-way (cuss/configmerge.py). Live configs are never
  overwritten wholesale.
- `install/` — `install.sh`, `install.ps1` (ASCII only), `build_release.py`.
- `dammit/vendor/` — pinned trees from `dammit/vendor_manifest.toml`,
  gitignored except `patches/` and `Versions.md`: DiffSynth-Studio at the
  **same SHA as FUK** (`acf2ad2`, 2.1.9) with FUK's patches (bump both
  projects together), and `cuss` (github.com/CastleGreyscale/cuss, the
  shared plumbing; bump deliberately, FUK pins the same repo).
- `dammit/resources/ucs/ucs_v8_2_1.csv` — official UCS table (753 CatIDs).
- `web/` — static landing site, built from fuk-ai.io (`../fuk/web`); see `web/README.md`.
  Its Mix demo is a JS port of `mix/loudness.py`: port loudness changes there too.

## Run / test
- `./setup.sh` (`DAMMIT_VENV`, `DAMMIT_CUDA`): uv, `vendor sync`, `uv sync
  --frozen`, `dammit setup`, frontend. `./start.sh [--lan]` = `dammit dev` →
  backend :8001, Vite :3001. Ports are offset from FUK's 8000/3000 on purpose.
- `venv/bin/pytest` — real suite, no GPU/network (uses `FakeEmbedder`).
  conftest.py points every DAMMIT_* and CUSS_* folder at a temp dir.
- `venv/bin/python tests/smoke_install.py` — setup → run → serve → stop.
- `venv/bin/ruff check dammit tests install`.
- `DAMMIT_CONFIG_DIR` / `DAMMIT_DATA_DIR` relocate config/data (tests, pods,
  throwaway servers — don't point experiments at the live index).
- Models: `dammit models get clap|demucs|<models.json key>` (CLAP into
  `<models_root>/laion/larger_clap_general`, converted to safetensors).

## Conventions
- Python 3.12, `from __future__ import annotations`, ruff line length 100.
  Package imports (`from dammit.core...`), not FUK's sys.path bare imports.
- Comments explain *why* (measured numbers, upstream quirks), like FUK.
- Routes: `setup_<feature>_routes(app, *, deps)` closures; no module globals.
- Long work = a job: `jobs.start(type, fn, gpu=..., exclusive=...)`; `fn`
  receives a `TaskContext` (`progress`, `log`, `check_cancel`). Core code
  only ever sees `TaskContext` — never the job dict. Raise `JobCancelled`
  (alias `GenerationCancelled` for FUK-ported code) to cancel.
- `gpu=True` jobs serialise on `JobManager.gpu_lock`. Scan and embed share the
  `index` exclusive slot (both write the catalog).
- GPU models are kept loaded, and freed by `POST /unload` (FUK calls it before
  its jobs) once nothing uses them: `core/gate.py`. `gpu=True` jobs hold the
  gate; anything else touching a GPU model wraps it in `gate.use()` (the
  embedder and vector store do). A new kept model goes in `_on_gpu`/`_free_gpu`
  in the server.
- Files are served by id only (catalog id, generation id, upload token) —
  never accept a client path to read.
- Diffusion models: add an entry to `models.json` (FUK shape + `runner`,
  `modes`, `max_seconds`, `defaults`) and, for a new family, a runner class
  registered in `engines/service._runner_classes` and a pipeline in
  `diffsynth_backend.PIPELINES`. Pipelines import lazily; nothing in the
  server imports DiffSynth until the first generation. Generations are
  `gpu=True` jobs in the `generate` exclusive slot.
- Frontend: plain JSX, no UI/state libraries. Classes `dm-` prefixed,
  localStorage keys `dammit_*`, one CSS file per area in `src/styles/`,
  tokens in `variables.css`: the same names and values as FUK's (the
  utilitarian, Nuke-style look), only the accent differs (teal; FUK is
  purple). `styles/cuss/base.css` is a copy of FUK's shared base; change both.
  Padding/margin/gap use the spacing tokens only: `tests/test_ui_css.py`
  fails otherwise, `dammit/ui/tools/spacing_sweep.py --write` fixes it.
  Inter is bundled (`@fontsource-variable/inter`).

## Index invariants (don't break these)
- Paths are stored relative to their root. Missing root dir, or an empty dir
  while the catalog has files for it → root **offline**, rows untouched.
- `quick_hash` = blake2b(size + first/last 64 KB). Moves keep the file id
  (and so embeddings). A changed file gets a new hash; its old vectors drop
  out automatically via `embed_state.quick_hash` — no shard rewrite.
- Shard `.npy` is written before its catalog transaction; an unrecorded shard
  is an orphan and harmless. Never record rows for a shard not yet on disk.
- Embed workers are **spawned**, not forked (the server has CUDA initialised).
- Playlists (Liked is the `kind='liked'` playlist) store catalog file ids, never
  paths, so they follow moves; missing files stay listed. Search within one is
  just `filters.playlist_id`.
- Export (`index/export.py`, `export_endpoints.py`) copies originals byte-for-byte
  by catalog id. The destination folder is the one client path accepted, and
  only to write copies into (`/api/fs/dirs` lists folder names, never files).
  Copies go via `.<name>.dammit-part` + rename, so nothing half-written looks
  finished; two sources with one name in a single run never overwrite each other.

## Generate invariants (M2)
- LTX audio output leads its input by 1054 samples (22 ms @ 48 kHz) and is
  phase-resynthesised. Retake/variation pad inputs by `PAD_S`, re-align with
  `output_lead_s`, and splice originals back outside regions — keep outputs
  on the input's timeline (M3 drops them back by onset).
- Variation `strength` is the starting sigma, not DiffSynth's raw
  denoising_strength (LTX's shifted schedule makes raw ≥0.5 ≈ pure noise).
- Generation ids match `GEN_ID_RE` before any path is built.

## Match invariants (M3)
- Sessions, stems and renders are 48 kHz float on the source timeline;
  render output length == source length. Don't introduce offsets.
- The bed is event id −1 (keep/swap only). Event ids are stable (`next_event_id`).
- Sources are referenced by hashed path id (`media.source_id`), never by path;
  `/api/match/sources` must not return paths.
- No embeddings → analysis skips CLAP entirely (the suite relies on this: no
  model load in tests).
- Silent videos are sources (bed-only sessions): `load_media(allow_silent=True)`
  gives silence for the picture's length; no Demucs, no events, and the bed is
  never audio-matched (that would match silence). A swapped bed on a silent
  source is levelled to `match.silent_bed_lufs`, not the (absent) floor.
- Shot description = Qwen-VL on FUK's external Ollama (`describe.py`),
  `keep_alive=0`, always inside a `gpu=True` job. Failure on analyse is a
  warning, never fatal. Tests point `describe.ollama_host` at a refusing port.

## Mix invariants (M4)
- Loudness is BS.1770-4 at 48 kHz (`mix/loudness.py`); the reference-tone
  test (−3.01 / 0.00 / −20.00 LUFS) must keep passing.
- Video is always stream-copied (`add_stream_from_template`), never
  re-encoded; audio is fitted to the picture's duration.
- Write-back beside FUK sources is opt-in and only ever creates `*_dammit.*`.
