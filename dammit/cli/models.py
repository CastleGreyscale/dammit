"""`dammit models list|get` — see and download model weights.

Three kinds of weights, one list:
  clap     the CLAP text/audio encoder behind Sound search and embedding
  demucs   dialogue separation for Match (optional: without it Match works on
           the full mix)
  <key>    the Generate tab's diffusion models (models.json)

All land in models_root (shared with FUK), so a model FUK already has is not
downloaded again. "Installed" means what the Generate tab means:
registry.missing_components finds nothing missing.
"""

from __future__ import annotations

from pathlib import Path

from cuss import cli

from dammit import paths
from dammit.core.engines.registry import load_models, missing_components
from dammit.core.match.separate import DEMUCS_REL

# Short licence notes, shown before anyone downloads gigabytes. Keep in step
# with THIRD_PARTY_LICENSES.md; "unverified" means nobody has read the model
# card's terms yet — check it before commercial use.
LICENCES = {
    "clap": "Apache-2.0 (LAION)",
    "demucs": "MIT (Meta)",
    "ltx25_audio": "LTX-2.x Community (<$10M revenue), as FUK's LTX-2",
    "ace15_turbo": "unverified: check the ACE-Step 1.5 model card",
    "ace15_base": "unverified: check the ACE-Step 1.5 model card",
}


def register(sub) -> None:
    p = sub.add_parser("models", help="list and download model weights")
    msub = p.add_subparsers(dest="models_command", metavar="<list|get>")

    lp = msub.add_parser("list", help="what's installed, sizes, licences")
    lp.add_argument("--json", action="store_true")
    lp.set_defaults(func=cmd_list)

    gp = msub.add_parser("get", help="download models by key")
    gp.add_argument("keys", nargs="*", help="clap, demucs, or a models.json key")
    gp.add_argument("--essentials", action="store_true",
                    help="clap + demucs: what Library and Match need (under 1 GB)")
    gp.add_argument("--source", choices=["huggingface", "modelscope"], default="huggingface",
                    help="try this hub first (the other is the fallback)")
    gp.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")
    gp.set_defaults(func=cmd_get)

    p.set_defaults(func=lambda a: p.print_help() or 0)


def _clap_id() -> str:
    from dammit.core.config import load_defaults

    return load_defaults()["embed"]["model_id"]


def _clap_installed(root: Path) -> bool:
    d = root / _clap_id()
    return (d / "config.json").is_file() and any(d.glob("*.safetensors"))


def model_rows() -> list[dict]:
    root = paths.models_root()
    rows = [
        {"key": "clap", "name": f"CLAP ({_clap_id()})", "kind": "search",
         "installed": _clap_installed(root), "missing": [], "size_gb": 0.8, "enabled": True,
         "required": True},
        {"key": "demucs", "name": "Demucs (dialogue separation)", "kind": "match",
         "installed": (root / DEMUCS_REL).is_file(), "missing": [], "size_gb": 0.1,
         "enabled": True, "required": False},
    ]
    for key, entry in load_models(paths.CONFIG_DIR).items():
        missing = missing_components(entry, str(root))
        rows.append({"key": key, "name": entry.get("label", key), "kind": "generate",
                     "installed": not missing, "missing": missing,
                     "size_gb": entry.get("size_gb"), "enabled": entry.get("enabled", True),
                     "required": False})
    for r in rows:
        r["licence"] = LICENCES.get(r["key"], "see THIRD_PARTY_LICENSES.md")
    return rows


def cmd_list(args) -> int:
    rows = model_rows()
    if args.json:
        cli.emit_json({"models_root": str(paths.models_root()), "models": rows})
        return 0
    cli.say(f"Models folder: {paths.models_root()}\n")
    for r in rows:
        # Pad before styling: ANSI codes would otherwise count toward the width.
        state = (cli.style(f"{'installed':<10}", "green") if r["installed"]
                 else f"{'missing':<10}")
        size = f"~{r['size_gb']} GB" if r.get("size_gb") else ""
        off = cli.style(" [disabled]", "dim") if not r["enabled"] else ""
        cli.say(f"  {r['key']:<14} {state} {size:>9}  {r['name']} · {r['licence']}{off}")
    cli.say("\nDownload with `dammit models get <key>` (`--essentials` = clap + demucs).")
    return 0


def cmd_get(args) -> int:
    rows = {r["key"]: r for r in model_rows()}
    keys = list(args.keys) + (["clap", "demucs"] if args.essentials else [])
    keys = list(dict.fromkeys(keys))
    if not keys:
        cli.fail("Name at least one model (or --essentials). See `dammit models list`.")
        return 2
    unknown = [k for k in keys if k not in rows]
    if unknown:
        cli.fail(f"Unknown model(s): {', '.join(unknown)}. See `dammit models list`.")
        return 2

    root = paths.models_root()
    cli.say(f"Models folder: {root}")
    for k in keys:
        size = f"~{rows[k]['size_gb']} GB" if rows[k].get("size_gb") else ""
        cli.say(f"  {k:<14} {size:>9}  {rows[k]['licence']}")
    if not cli.confirm("Download these now?", True, assume_yes=args.yes):
        return 1

    from dammit.utils import download_models as dl

    root.mkdir(parents=True, exist_ok=True)
    failures = []
    for k in keys:
        cli.step(f"{k}")
        if k == "clap":
            try:
                dl.ensure_model(_clap_id(), {"models_root": str(root)}, log=cli.say)
            except Exception as e:
                failures.append(f"clap: {e}")
            continue
        if k == "demucs":
            model_id, pattern = DEMUCS_REL.rsplit("/", 1)
            targets = [(model_id, pattern)]
        else:
            targets = dl.entry_targets(load_models(paths.CONFIG_DIR)[k])
        for model_id, pattern in targets:
            if dl.download_component(model_id, pattern, models_root=root, prefer=args.source,
                                     log=cli.say) is None:
                failures.append(f"{k}: {model_id}/{pattern}")
    if failures:
        cli.fail(f"{len(failures)} download(s) failed:")
        for f in failures:
            cli.say(f"    {f}")
        cli.say("Re-run the same command to resume; finished files are skipped.")
        return 1
    cli.ok("Done. Restart DAMMIT if it's running.")
    return 0
