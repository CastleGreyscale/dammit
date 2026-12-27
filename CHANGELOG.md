# Changelog

All notable changes to DAMMIT. Releases are tagged `vX.Y.Z`; the release workflow
publishes the section for that version as the GitHub release notes.

## [Unreleased]

### Added
- **DAMMIT makes room on the GPU for FUK.** Models stay loaded between uses: CLAP and the library's vectors after a search, Demucs after a match, ACE-Step after a generation. FUK now asks DAMMIT to let go of them before it runs a job (`POST /unload`), and they load again when next needed. A running DAMMIT job finishes first. Models that are offloaded to RAM (LTX-2.5) stay cached there.

## [0.1.5] - 2026-12-24

### Fixed
- **`dammit update` failed on Windows** with "Unexpected UTF-8 BOM". The Windows installer saved the install record with a byte-order mark, which `update` couldn't read. The installer now saves it without one, and `update` reads either. Installs from earlier releases: run the installer one-liner again instead of `dammit update`.

## [0.1.4] - 2026-12-24

### Fixed
- **Windows: DAMMIT starts again when Smart App Control blocks its Python.** Smart App Control can block a venv's `python.exe` that ran fine before ("An Application Control policy has blocked this file"), and keep blocking it for a while. The `dammit` launcher now checks that Python starts. If it doesn't, the launcher writes fresh copies of the Python files so Windows checks them again. If Windows still blocks it, the launcher says why and what to try, and waits for a key press so a Start Menu window doesn't close before you can read it. Installs get the new launcher with their next update.

### Changed
- **DiffSynth-Studio 2.2.5** (was 2.1.9), the same version as FUK. Models load faster from disk: about 1.3× for LTX-2.5 in FUK's measurements. Installs gain one small dependency, `entropack`.

## [0.1.3] - 2026-12-09

### Added
- **From FUK:** FUK's *Send to DAMMIT* opens the clip in the Match tab, ready to analyse. Renders made inside FUK projects are listed automatically: FUK shares its recently opened projects' render folders in `cuss.toml`, and they're always included alongside any `match.source_roots`.
- **AAF export for sound editors.** The Mix tab can add `edit.aaf` to an export. It opens in Pro Tools and Resolve/Fairlight with the render laid out as an editable session: dialogue, the original effects, the bed, every library sound as its own clip with handles, and generated takes. Audio is embedded, so it's one file to hand off.
- Renders keep their layers (original, bed, generated) and how each library sound was read, which the AAF needs. Older renders: render again to export them.

### Changed
- *Also save next to the FUK generation* is on by default, so a FUK render's mix shows up in FUK's history. It only adds `_dammit` files; FUK's own are never touched.

## [0.1.2] - 2026-12-07

### Fixed
- **Windows launcher:** `dammit` now runs `python -m dammit.cli` instead of the generated `dammit.exe`, which Windows Smart App Control blocked ("blocked by device settings").

## [0.1.1] - 2026-12-07

### Fixed
- **Windows installer:** a failure no longer closes the PowerShell window. Run with `irm | iex`, the installer used to `exit` on any error, which closed the window before the message could be read. The error, the failing step and a log path (`%TEMP%\dammit-install.log`) now stay on screen. uv's own installer runs separately so it can't close the window either, and the NVIDIA driver check can't trip Windows PowerShell 5.1 any more.

## [0.1.0] - 2026-12-07

First tagged release. The headline is installing in one command on Linux and Windows,
the same way as FUK.

### Added
- **One-line installers**: `install.sh` for Linux and `install.ps1` for native Windows (no WSL, no admin). They bring their own Python via uv, pick the CUDA 13.2 or 12.6 PyTorch build from your driver, and add a `dammit` command plus a menu / Start Menu entry.
- **The `dammit` command**: `setup`, `run`, `dev`, `doctor`, `models list|get`, `config show|set|update`, `update`, `vendor sync|status|export`. Status commands take `--json`. Same commands as FUK's `fuk`.
- **`dammit run`** serves the built UI and the API on one port (8001). No Node at runtime.
- **`dammit doctor`** checks the GPU, the driver vs the CUDA build, the config, the models folder, CLAP / Demucs / Generate models, library folders, the index, vendor trees, the UI build, Match's FUK source, the port and Ollama. Each problem comes with its fix.
- **`dammit models get`** downloads CLAP, Demucs and the Generate models into the models folder shared with FUK (Hugging Face first, ModelScope as the fallback), with licence notes first.
- **Config updates**: settings live in platform folders (`~/.config/cuss/dammit`, `%APPDATA%\cuss\dammit`) and `dammit config update` merges a new version's settings into yours, keeping your changes. Git checkouts keep their in-repo folders.
- **The UI takes FUK's look**: utilitarian (flat, 12px, neutral grays, teal accent), Inter bundled, one spacing scale, footer tabs fixed at the centre, and a prompt text-size slider on the Generate tab (`ui.prompt_font_px`).

### Changed
- Shared plumbing comes from [cuss](https://github.com/CastleGreyscale/cuss) (pinned), the same code FUK uses.
- Match finds FUK's output through the shared `cuss.toml` instead of a hard-coded path.
- `setup.sh` is now a short uv-based script for git checkouts, and `start.sh` runs `dammit dev`.

### Fixed
- A clean install no longer crashes when Match describes a shot (`httpx` was only a dev dependency).
- JSON files are read as UTF-8 on every platform.
