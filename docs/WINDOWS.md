# DAMMIT on Windows

DAMMIT runs natively on Windows 10/11 (64-bit). You don't need WSL, admin rights or Developer Mode, and you don't need to install Python yourself. Library browsing, metadata search, Match and Mix work on any machine. Embedding (Sound search) and Generate want an NVIDIA GPU.

## Install

Open **PowerShell** (not as administrator) and run:

```powershell
irm https://github.com/CastleGreyscale/dammit/releases/latest/download/install.ps1 | iex
```

The installer:

1. Installs [uv](https://docs.astral.sh/uv/), which provides Python 3.12 and the packages.
2. Downloads the latest DAMMIT release into `%LOCALAPPDATA%\cuss\apps\dammit\`.
3. Builds the environment with PyTorch for CUDA 13.2 (CUDA 12.6 if your driver is older than 580). The first install downloads about 6 GB. With FUK installed, uv reuses FUK's downloads.
4. Adds a `dammit` command (in `%LOCALAPPDATA%\cuss\bin`, added to your user PATH) and a **DAMMIT** Start Menu entry.
5. Runs `dammit setup`, which asks where model weights go (FUK's folder when FUK is installed), then checks the install.

Then open a new terminal and run `dammit run`, or use the Start Menu entry. Get CLAP for Sound search with `dammit models get clap`.

## Library folders

- Add drives and folders as usual in the Library tab: `D:\SFX\BOOM`, or a network share such as `\\nas\sfx`.
- A root that isn't reachable (an unplugged drive, a share that's offline) is marked **offline**, and its catalog rows are kept until it comes back.
- Catalog paths are stored relative to their root, so a library that moves to another drive letter only needs its root edited.
- Put the index (`index_dir` in `defaults.json`) on a fast local drive, not the share.

## Things that differ from Linux

| | Windows |
|---|---|
| Long paths | Some model repos nest deeply. If `dammit doctor` warns about long paths, enable *Win32 long paths* (Group Policy, or registry `LongPathsEnabled = 1`, which needs admin once), then reboot. |
| Drag to a DAW | Works from Chromium-based browsers (Chrome, Edge), as on Linux. |

## Troubleshooting

Run `dammit doctor`. It checks the driver, the PyTorch build, the config, models, library folders and the port, and explains each fix.

- **"PyTorch is the CPU-only build"**: run the install command again.
- **Driver too old**: update the NVIDIA driver to 580+, or install the CUDA 12.6 build: `$env:DAMMIT_CUDA='cu126'; irm https://github.com/CastleGreyscale/dammit/releases/latest/download/install.ps1 | iex`
- **Port 8001 in use**: `dammit run --port 8011`, or `dammit config set port 8011` to make it stick.
