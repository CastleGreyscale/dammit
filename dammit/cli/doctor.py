"""`dammit doctor` — generic CUSS checks plus DAMMIT's own layers.

Each problem comes with its fix. --json is the contract the Tauri shell reads.
Same framework and result ids style as `fuk doctor`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from cuss import config as cuss_config
from cuss import doctor as d

from dammit import paths

DEFAULT_PORT = 8001
CU126_HINT = "or install the cu126 build: `uv sync --frozen --extra cu126`"


def register(sub) -> None:
    p = sub.add_parser("doctor", help="check every layer of the install")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--no-gpu", action="store_true",
                   help="skip GPU/torch checks (CI machines have no GPU)")
    p.set_defaults(func=cmd_doctor)


def cmd_doctor(args) -> int:
    return d.report(run_checks(gpu=not args.no_gpu), as_json=args.json, app="dammit")


def run_checks(*, gpu: bool = True) -> list[d.Result]:
    checks = [d.check_platform, d.check_windows_long_paths, d.check_python]
    if gpu:
        # Indexing and search run on 8 GB; generation wants far more (LTX-2.5
        # streams a 42 GB DiT through CPU offload), which the models check covers.
        checks += [lambda: d.check_gpu(min_vram_gb=8), lambda: d.check_torch(CU126_HINT)]
    checks += [
        check_config,
        check_models_root,
        check_models,
        check_library,
        check_folders,
        check_vendor,
        check_frontend,
        check_match_sources,
        lambda: d.check_port(port()),
        check_describe,
    ]
    return d.run(checks)


def port() -> int:
    return int(os.environ.get("DAMMIT_PORT")
               or cuss_config.get("apps.dammit.port", DEFAULT_PORT))


def _defaults() -> dict:
    from dammit.core.config import load_defaults

    return load_defaults()


# ── DAMMIT checks ────────────────────────────────────────────────────────────

def check_config() -> list[d.Result]:
    cfg, source = paths.APP.resolve_with_source("config")
    missing = [n for n in ("models.json", "defaults.json") if not (cfg / n).is_file()]
    if missing:
        return [d.Result("dammit.config", "Config", d.FAIL,
                         f"{', '.join(missing)} missing in {cfg}", fix="Run `dammit setup`.")]
    results = [d.Result("dammit.config", "Config", d.PASS, f"Config: {cfg} ({source})")]
    for name in ("models.json", "defaults.json"):
        try:
            json.loads((cfg / name).read_text(encoding="utf-8"))
        except ValueError as e:
            results.append(d.Result(
                f"dammit.config.{name}", "Config", d.FAIL, f"{name} is not valid JSON: {e}",
                fix=f"Fix the file, or delete it and run `dammit setup` to restore the "
                    f"template ({paths.TEMPLATES_DIR / name})."))
    try:
        from dammit.cli.setup import update_configs

        pending = sum(len(c) for c in update_configs(dry_run=True).values())
    except Exception as e:  # malformed JSON is reported above
        pending = 0
        results.append(d.Result("dammit.config.update", "Config", d.WARN,
                                f"Couldn't compare config with this version's templates: {e}"))
    if pending:
        results.append(d.Result(
            "dammit.config.update", "Config", d.WARN,
            f"{pending} setting(s) from this version aren't in your config yet",
            fix="`dammit config update --dry-run` to review, then `dammit config update`."))
    if source == "legacy":
        results.append(d.Result("dammit.layout", "Config", d.PASS,
                                "Using the in-repo folders of a git checkout (legacy layout)"))
    return results


def check_models_root() -> list[d.Result]:
    root = paths.models_root()
    results = [d.check_dir_writable(root, "dammit.models_root", "Models folder"),
               d.check_disk_free(root, "disk.models", "Models drive")]
    shared = cuss_config.get("models_dir")
    if shared and Path(shared).expanduser().resolve() != root.resolve():
        results.append(d.Result(
            "dammit.models_root.drift", "Config", d.WARN,
            f"DAMMIT's models_root ({root}) isn't the shared models_dir ({shared}) FUK uses, "
            f"so shared weights (LTX-2.5, Demucs) may download twice",
            fix="`dammit config set models_dir <folder>` to use one folder for both."))
    return results


def check_models() -> list[d.Result]:
    try:
        from dammit.cli.models import model_rows

        rows = {r["key"]: r for r in model_rows()}
    except Exception as e:
        return [d.Result("dammit.models", "Models", d.WARN, f"Couldn't read the models: {e}")]
    results = []
    if rows["clap"]["installed"]:
        results.append(d.Result("dammit.models.clap", "Models", d.PASS, "CLAP installed"))
    else:
        results.append(d.Result(
            "dammit.models.clap", "Models", d.WARN,
            "CLAP not downloaded: Sound search and embedding won't work (metadata search does)",
            fix="`dammit models get clap` (under 1 GB)."))
    if not rows["demucs"]["installed"]:
        results.append(d.Result(
            "dammit.models.demucs", "Models", d.SKIP,
            "Demucs not downloaded: Match works on the full mix instead of separated effects",
            fix="`dammit models get demucs` (84 MB)."))
    gen = [r for r in rows.values() if r["kind"] == "generate" and r["enabled"]]
    ready = [r["key"] for r in gen if r["installed"]]
    if ready:
        results.append(d.Result("dammit.models.generate", "Models", d.PASS,
                                f"Generate: {', '.join(ready)}"))
    else:
        results.append(d.Result(
            "dammit.models.generate", "Models", d.SKIP,
            "No Generate model downloaded (Library, Match and Mix don't need one)",
            fix="`dammit models list`, then `dammit models get <key>`."))
    return results


def check_library() -> list[d.Result]:
    roots = _defaults().get("library_roots") or []
    if not roots:
        return [d.Result("dammit.library", "Library", d.WARN, "No library folders yet",
                         fix="Add one in the Library tab (+), then Scan.")]
    offline = [r.get("label") or r.get("path") for r in roots
               if not Path(r.get("path", "")).is_dir()]
    if offline:
        return [d.Result("dammit.library", "Library", d.WARN,
                         f"Offline library folder(s): {', '.join(map(str, offline))}",
                         fix="Mount the drive; offline roots keep their catalog rows.")]
    return [d.Result("dammit.library", "Library", d.PASS, f"{len(roots)} library folder(s)")]


def check_folders() -> list[d.Result]:
    cfg = _defaults()
    index_dir = Path(cfg.get("index_dir") or paths.DATA_DIR / "index")
    return [d.check_dir_writable(paths.DATA_DIR, "dammit.dir.data", "Data folder", create=True),
            d.check_dir_writable(index_dir, "dammit.dir.index", "Index folder", create=True),
            d.check_disk_free(index_dir, "disk.index", "Index drive", warn_gb=10)]


def check_vendor() -> list[d.Result]:
    results = []
    for module, name in (("diffsynth", "DiffSynth-Studio"), ("cuss", "cuss")):
        try:
            __import__(module)
        except Exception as e:
            results.append(d.Result(
                f"dammit.vendor.{module}", "Vendor", d.FAIL, f"{name} does not import: {e}",
                fix="Reinstall (release) or `python -m dammit.cli vendor sync` + `uv sync` (git)."))
    if not results:
        results.append(d.Result("dammit.vendor", "Vendor", d.PASS, "Vendor trees present"))
    return results


def check_frontend() -> d.Result:
    if (paths.DIST_DIR / "index.html").is_file():
        return d.Result("dammit.frontend", "UI", d.PASS, "Built UI present")
    return d.Result("dammit.frontend", "UI", d.WARN,
                    "Built UI missing (dammit/ui/dist) — `dammit run` needs it",
                    fix="Release installs ship it. In a git checkout: "
                        "`cd dammit/ui && bun run build`, or use `dammit dev`.")


def check_match_sources() -> d.Result:
    roots = (_defaults().get("match") or {}).get("source_roots") or []
    if roots:
        live = [r for r in roots if Path(r).is_dir()]
        status = d.PASS if live else d.WARN
        return d.Result("dammit.match.sources", "Match", status,
                        f"Match sources: {len(live)}/{len(roots)} folder(s) found",
                        fix=None if live else "Check match.source_roots in defaults.json.")
    fuk = paths.fuk_cache_dir()
    if fuk.is_dir():
        return d.Result("dammit.match.sources", "Match", d.PASS, f"Match source: FUK ({fuk})")
    return d.Result("dammit.match.sources", "Match", d.SKIP,
                    "No FUK output found to match (dropping a clip on Match still works)",
                    fix="Install FUK, or set match.source_roots in defaults.json.")


def check_describe() -> d.Result:
    desc = _defaults().get("describe") or {}
    if not desc.get("enabled", True):
        return d.Result("dammit.describe", "Match", d.SKIP, "Shot description disabled")
    host = (os.environ.get("OLLAMA_HOST") or desc.get("ollama_host")
            or cuss_config.get("services.ollama_host") or "http://localhost:11434")
    return d.check_ollama(host, desc.get("model"))
