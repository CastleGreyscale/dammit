# Third-Party Licenses

DAMMIT is Apache-2.0 ([LICENSE](LICENSE)). This lists what it ships or downloads, and the terms that come with each. Check a model's own card before commercial use: this file is a summary, not legal advice.

## Shipped in the release archive

| Component | Licence | Notes |
|---|---|---|
| [DiffSynth-Studio](https://github.com/modelscope/DiffSynth-Studio) | Apache-2.0 | Vendored at FUK's pin, with FUK's patches (`dammit/vendor/patches/`). |
| [cuss](https://github.com/CastleGreyscale/cuss) | MIT OR Apache-2.0 | Shared CUSS plumbing, vendored at a pinned commit. |
| [Inter](https://github.com/rsms/inter) via [@fontsource-variable/inter](https://fontsource.org/fonts/inter) | SIL OFL 1.1 | UI typeface, built into `dammit/ui/dist`. |
| [UCS](https://universalcategorysystem.com) category table (`dammit/resources/ucs/`) | UCS terms | The official Universal Category System list, v8.2.1. See the UCS site for its terms. |

Python packages are installed from PyPI and the PyTorch index under their own licences (`uv.lock` lists them). AAF export uses [pyaaf2](https://github.com/markreidvfx/pyaaf2) (MIT).

## Model weights (downloaded on request, never bundled)

`dammit models get` shows these notes before it downloads anything.

| Model | Repo | Licence | Commercial |
|---|---|---|---|
| CLAP | `laion/larger_clap_general` | Apache-2.0 | ✅ |
| Demucs (repackaged) | `DiffSynth-Studio/Demucs-Repackage` | MIT (Meta's Demucs) | ✅ |
| LTX-2.5 | `Lightricks/LTX-2.5` | LTX-2.x Community Licence | ⚠️ Free under $10M annual revenue (the same terms FUK lists for LTX-2) |
| ACE-Step 1.5 (turbo, base) | `ACE-Step/Ace-Step1.5`, `ACE-Step/acestep-v15-base` | **Unverified** | ⚠️ Read the model card before commercial use |

Shot description (Match) runs on your own [Ollama](https://ollama.com) server with a model you choose; DAMMIT doesn't download or ship it.
