# Indexing system

**Status:** implemented (M1). **Owner:** DAMMIT core.
A living document: amend it in place when the design changes.

## Goal

Make a 50k–300k file, 1–5 TB SFX library (BOOM) searchable three ways:
- by **metadata**: UCS category, filename, bext description, iXML/Soundminer fields
- by **description**: CLAP text → audio
- by **example**: CLAP audio → audio

It has to work with libraries spread over drives and NAS shares that come and go.

## Pieces

| Module | Job |
|---|---|
| `core/index/metadata.py` | Chunk walker for RIFF/RF64/BW64 (fmt, ds64, bext, iXML, LIST/INFO), AIFF/AIFC and FLAC. Never reads audio data. |
| `core/index/ucs.py` | UCS v8.2.1 table (753 CatIDs) and the UCS filename parser. A first block only counts as a CatID if it is in the table. |
| `core/index/fields.py` | Picks the catalog columns from the raw metadata, using an ordered list of sources per column. |
| `core/index/catalog.py` | SQLite (WAL): roots, files, meta, FTS5 (`files_fts`, `ucs_fts`), embedding bookkeeping. |
| `core/index/scanner.py` | Incremental multi-root scan with move detection and offline handling. |
| `core/index/embedder.py` | CLAP via `transformers.ClapModel` (`laion/larger_clap_general`, 48 kHz, 512-d). |
| `core/index/embed_job.py` | Spawned decode workers, then GPU batches, then fp16 `.npy` shards. Resumable. |
| `core/index/vectors.py` | Every valid window held in one torch matrix. Exact top-k, best window per file. |
| `core/index/search.py` | Metadata, semantic and hybrid search (reciprocal rank fusion, k=60). |

## Scan

1. Walk each root with `os.scandir`, skipping hidden files and AppleDouble `._*`.
2. Diff `(size, mtime_ns)` against the catalog. Unchanged files cost one `stat` and no reads, so a re-scan of an unchanged library is mostly directory listing.
3. Mark vanished files `missing`. Never delete them.
4. Fingerprint new files with `quick_hash`: blake2b over the size plus the first and last 64 KB. A hash that matches a `missing` file means the file moved. The move keeps the file id, so the embeddings survive renames and reorganisations.
5. Parse metadata on a thread pool and write to the catalog in batches of 500.

A root is marked **offline**, with its rows left untouched, when:
- its path doesn't exist, or
- it is an empty directory while the catalog holds files for it (an unmounted mount point).

## Metadata precedence

| Column | Sources, first non-empty wins |
|---|---|
| UCS CatID | filename → iXML `USER.CATID` / `ASWG.CATID` → `USER.CATEGORY`+`SUBCATEGORY` pair → free-text category (stored without a CatID) |
| description | bext Description → `USER.DESCRIPTION` → `ASWG.NOTES` → `NOTE` → INFO comment / vorbis description |
| FXName, CreatorID, SourceID | UCS filename → `USER.*` → `ASWG.*` → title tag → file stem |
| library | `USER.LIBRARY` → `ASWG.LIBRARY` → INFO product / album → SourceID |

`meta.ucs_source` records which source supplied the category: `filename`, `ixml`, `ixml-pair` or `ixml-free`.

## Embeddings

**Windows.** Each file is cut into 10 s windows with a 5 s hop, plus one final window flush with the end of the file.
- Past `max_windows` (12), the windows are spread evenly across the whole file instead, so long ambiences are still sampled end to end.
- Silent windows (RMS < 1e-4) are dropped unless every window is silent.
- Short files get one window, which CLAP repeat-pads.

**Why per-window.** The vectors are per window, not one average per file. A short event in the scratch track (M3) has to match the part of a long file that contains it. Search returns each file's best window and its start time, and audition starts there.

**Storage.**
- Shards are fp16 `.npy` files under `index_dir/vectors/<model>/`.
- `embeddings` maps each (shard, row) to a (file, window, t_start).
- `embed_state` records which `quick_hash` was embedded. When a file changes, its hash changes, and its old rows stop counting without any shard being rewritten.

**Model swap.** Every row is keyed by `model_id`. Changing `embed.model_id` just means running Embed again; the old vectors stay on disk until they are pruned.

**Search cost.** About 1M windows × 512 × fp16 is roughly 1 GB on the GPU. A query is one matmul, a scatter-max per file, and a top-k. There is no ANN index, and FAISS is not needed at this scale.

## Measured

Measured on an RTX 4090 with laion/larger_clap_general:
- GPU forward, fp16: about 0.7 ms per window (64-window batch: 46 ms).
- Log-mel feature extraction, CPU, one core: about 17 ms per window. It runs in `decode_workers` spawned processes, and is the real bottleneck alongside file I/O.
- fp16 and fp32 embeddings agree to cosine 1.000.

**Rough estimate for BOOM.** 300k files × about 3 windows ≈ 1M windows. At 6 workers that is about 50 minutes of mel extraction, so on local NVMe it should take roughly 1–2 hours. On NAS, file reads will dominate.

**BOOM ONE, first real run (2026-12-02).**
- The library: 68,485 files, 1.06 TB, 460 h of audio. It is almost all 96 kHz / 24-bit stereo, plus 1.8k files at 192 kHz.
- It sits on an NFS share over gigabit (`192.168.4.24:/mnt/raid/assets`).
- **Metadata quality is clean.** Every file is UCS-tagged: 68,440 from the filename and 45 from the iXML category pair. Every file but 5 has a bext description ending in a keyword list. The `library` field holds the release ("BOOM ONE", "BOOM ONE Update 24-02", and so on), 50 values in all, across 666 CatIDs.
- **Scan:** 50.6 min, about 22 files/s, with `scan_workers=8`. It is limited by NFS round-trips: quick_hash reads 128 KB per file plus header chunks. Re-scans only `stat` each file, so they should be much faster.
- **Embed:** 2 h 12 min (7,933 s, 31k files/h, about 8.6 files/s average), 0 errors. It produced 212,499 windows (3.1 per file) in 137 shards: 208 MB of vectors plus a 335 MB catalog. The rate early in the run was 6.4 files/s.
  - The NIC stays pinned at 110 MB/s (the full gigabit link) while the GPU sits at about 1%.
  - Most files are under 60 s, so the windows cover all of the file. At 96k stereo, that means the whole 1 TB crosses the wire.
  - This is a network limit, not a code limit. The only real fixes are a local copy or a faster link.
  - The overlapping 50% hop windows are read twice, but the second read is served from the NFS page cache.


## Text search tuning (measured on BOOM ONE)

The eval uses 30 text queries, with precision@10 counted as hits on the expected UCS CatID prefixes. The scripts are not kept. To reproduce, embed the queries, score every window, and aggregate per file.

| Query vector | Aggregation | P@10 |
|---|---|---|
| raw text | best window | 0.51 |
| "This is a sound of {}" | best window | 0.56 |
| mean(raw, template) | best window | 0.58 |
| mean(raw, template) | best − 0.03·ln(n_windows) | **0.66** |

The two halves of the ensemble fail on different queries:
- "gunshot": raw 10/10, template 4/10.
- "dog barking": raw 0/10, template 9/10.

Without the length penalty, 100–400 s ambiences that contain a few barks or chirps outrank every ANMLDog or BIRD one-shot. A long file gets up to 12 windows, and so up to 12 chances at the max.

The penalty is applied to text queries only. On audio→audio "Similar" queries it made no difference: same-CatID P@10 stayed at 0.50 across penalties from 0 to 0.05.

Through the real `Searcher` on 8 queries, the old setup scored 0.38 semantic and 0.61 hybrid. The new one scores **0.74** and **0.85**. The settings are `search.text_template` and `search.text_length_penalty`; set the penalty to 0 to turn it off.

**Metadata.** The FTS query drops stopwords and trims plurals ("footsteps*" would miss "footstep"). When the all-words AND finds fewer than 20 files, OR matches are appended below the AND matches. Why: "footstep on wet pavement" used to match nothing, because "pavement" never occurs in BOOM, so hybrid fell back to pure CLAP and put *Goat Chew* first.

Still weak: queries the library barely covers in isolation, such as "baby crying" and "telephone ringing", and "distant X", where CLAP prefers ambiences that contain X.

## Not yet

- Pruning orphaned and stale shard rows. Rows are only filtered today, not deleted, so the store grows with re-embeds until pruned.
- Purging `missing` files after N days.
- Soundminer's proprietary `SMED` chunk. BOOM also writes iXML, which is covered.
