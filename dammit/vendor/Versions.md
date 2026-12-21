# Vendored Dependency Versions

## DiffSynth-Studio
- **Commit:** `7388cfb3e3e097fad41a4c657b0c6774fad8d980` (version 2.2.5, 2026-12-17).
  Was `acf2ad2` / 2.1.9 until 2026-12-21.
- **Same pin as FUK** (`fuk/vendor_manifest.toml`). The projects share a
  models_root and the same pipelines; bump both together and re-run
  both projects' checks.
- **Patches:** `patches/0001`, `0002`, `0004`, `0005`, `0006`, copied verbatim
  from FUK. See `patches/README.md` (FUK's write-up) for what each fixes and
  why, and "The 2.2.5 bump" there for what changed and the measurements.
  `0004` (LTX-2 ref-list aliasing) matters for DAMMIT's LTX-2.5 audio paths; the
  Wan/VACE/MiniMax ones are inert here but kept so the tree is byte-identical to
  FUK's. `0003` was dropped at 2.2.5: upstream fixed the non-recurse wrapper
  device bug it worked around.
- **Reader setting:** `diffsynth_backend._setup_env` sets
  `DIFFSYNTH_SAFETENSORS_IO_SEGMENT=0`, as FUK does. 2.2.5's reader otherwise
  shares 1 GB slabs between tensors, and every deepcopy of an offloaded layer
  clones a whole slab.
- **Used from:** M2 (Generate tab). M1 indexing/search does not import it.
