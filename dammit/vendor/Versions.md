# Vendored Dependency Versions

## DiffSynth-Studio
- **Commit:** `acf2ad29c65f436633f57beec1caaa1296760331` (version 2.1.9, 2026-10-09)
- **Same pin as FUK** (`fuk/vendor/Versions.md`). The projects share a
  models_root and, from M2, the same pipelines; bump both together and re-run
  both projects' checks.
- **Patches:** `patches/0001`–`0006`, copied verbatim from FUK. See
  `patches/README.md` (FUK's write-up) for what each fixes and why.
  `0003` (non-recurse wrapper device) and `0004` (LTX-2 ref-list aliasing)
  matter for DAMMIT's planned LTX-2.5 audio paths; the Wan/VACE/MiniMax ones are
  inert here but kept so the tree is byte-identical to FUK's.
- **Used from:** M2 (Generate tab). M1 indexing/search does not import it.
