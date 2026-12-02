# DAMMIT — working notes for Claude

Diffusion Audio Matching, Mixing & Indexing Toolkit. Sibling of FUK
(`/home/brad/ai/fuk`) and follows its conventions; where this file is silent,
do what FUK does.

## Layout
- `dammit/core/` — no web code. `index/` (catalog, scanner, metadata, ucs,
  fields, embedder, embed_job, vectors, search), `audio_io.py`, `config.py`,
  `task.py`. Later: `engines/` (M2 DiffSynth), `match/` (M3), `mix/` (M4).
- `dammit/ui/` — FastAPI server **and** the React app (same as FUK).
  `dammit_web_server.py` (core routes), `jobs.py` (job records/SSE/capture),
  `*_endpoints.py` feature routes, `src/` React.
- `dammit/config` → `/home/brad/ai/dammitData/configs`, `dammit/ui/data` →
  `/home/brad/ai/dammitData/data` (separate private git repo, like fukData).
  `*.json.template` are written by `setup.sh` on every run; live configs are
  gitignored and never overwritten.
- `dammit/vendor/` — pinned upstream trees, gitignored except `patches/` and
  `Versions.md`. DiffSynth-Studio is pinned to the **same SHA as FUK**
  (`acf2ad2`, 2.1.9) with FUK's patches; bump both projects together.
- `dammit/resources/ucs/ucs_v8_2_1.csv` — official UCS table (753 CatIDs).

## Run / test
- `./setup.sh` (`DAMMIT_VENV`, `DAMMIT_TORCH_INDEX`, `DAMMIT_SKIP_DIFFSYNTH`,
  `DAMMIT_DIFFSYNTH_URL`), `./start.sh [--lan]` → backend :8001, Vite :3001.
  Ports are offset from FUK's 8000/3000 on purpose.
- `./venv/bin/pytest` — real suite, no GPU/network (uses `FakeEmbedder`).
- `./venv/bin/ruff check dammit tests`.
- `DAMMIT_CONFIG_DIR` / `DAMMIT_DATA_DIR` relocate config/data (tests, pods,
  throwaway servers — don't point experiments at the live index).
- Models: `./venv/bin/python -m dammit.utils.download_models` (CLAP into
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
- Files are served by catalog id only — never accept a client path to read.
- Frontend: plain JSX, no UI/state libraries. Classes `dm-` prefixed,
  localStorage keys `dammit_*`, one CSS file per area in `src/styles/`,
  tokens in `variables.css` (teal accent; FUK is purple).

## Index invariants (don't break these)
- Paths are stored relative to their root. Missing root dir, or an empty dir
  while the catalog has files for it → root **offline**, rows untouched.
- `quick_hash` = blake2b(size + first/last 64 KB). Moves keep the file id
  (and so embeddings). A changed file gets a new hash; its old vectors drop
  out automatically via `embed_state.quick_hash` — no shard rewrite.
- Shard `.npy` is written before its catalog transaction; an unrecorded shard
  is an orphan and harmless. Never record rows for a shard not yet on disk.
- Embed workers are **spawned**, not forked (the server has CUDA initialised).
