"""`dammit setup` — everything after the Python environment exists.

The bootstrap scripts (install/install.sh, install.ps1) only get uv, the
release and the environment in place, then call this. All real install logic
lives here, in Python, so it's the same on Linux and Windows and the future
Tauri first-run wizard can drive it (`dammit setup --json --yes`). Same shape
as FUK's `fuk setup`.

Re-runnable: every step skips what's already done. Live configs are created
from dammit/config_templates/ when missing; existing ones get this version's
new settings through the three-way merge (cuss/configmerge.py) and are never
overwritten wholesale.

Nothing is downloaded here: model weights come from `dammit models get`, and
DAMMIT needs no ffmpeg (audio and video decode through soundfile and PyAV).
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from cuss import cli
from cuss import config as cuss_config
from cuss import paths as cuss_paths

from dammit import paths

DEFAULT_PORT = 8001   # FUK is 8000; both run side by side


def register(sub) -> None:
    p = sub.add_parser("setup", help="first-run setup (safe to re-run)")
    p.add_argument("--models-dir", type=Path, help="where model weights go (shared with FUK)")
    p.add_argument("-y", "--yes", action="store_true", help="accept defaults, no prompts")
    p.add_argument("--json", action="store_true", help="machine-readable summary (implies --yes)")
    p.set_defaults(func=cmd_setup)


def cmd_setup(args) -> int:
    yes = args.yes or args.json
    summary: dict = {"steps": []}

    def record(step: str, status: str, detail: str = "") -> None:
        summary["steps"].append({"step": step, "status": status, "detail": detail})
        if not args.json:
            {"ok": cli.ok, "skip": cli.ok, "warn": cli.warn, "fail": cli.fail}[status](
                f"{step}: {detail}" if detail else step)

    models_dir = choose_models_dir(args.models_dir, yes=yes, quiet=args.json)
    write_configs(models_dir, record)
    publish_settings(record)
    for d in (paths.DATA_DIR,):
        d.mkdir(parents=True, exist_ok=True)

    from cuss import doctor as d

    from dammit.cli.doctor import run_checks

    results = run_checks(gpu=True)
    summary["doctor"] = {"status": d.worst(results), "results": [r.to_dict() for r in results]}
    if args.json:
        cli.emit_json(summary)
        return 0 if not any(s["status"] == "fail" for s in summary["steps"]) else 1

    cli.say()
    cli.say(cli.style("Checking the install (dammit doctor):", "bold"))
    d.report(results)
    cli.say()
    cli.say("Start DAMMIT with:  " + cli.style("dammit run", "bold"))
    cli.say("Models: `dammit models list`, then `dammit models get clap` for Sound search.")
    return 0


# ── Config ───────────────────────────────────────────────────────────────────

def current_models_dir() -> Path | None:
    """The models folder already configured: DAMMIT's own, else the shared one
    (FUK's, when FUK is installed), else None on a fresh machine."""
    defaults = paths.CONFIG_DIR / "defaults.json"
    try:
        root = json.loads(defaults.read_text(encoding="utf-8")).get("models_root")
        if root:
            return Path(root).expanduser()
    except (OSError, ValueError):
        pass
    shared = cuss_config.get("models_dir")
    return Path(shared).expanduser() if shared else None


def choose_models_dir(given: Path | None, *, yes: bool, quiet: bool) -> Path:
    if given:
        return given.expanduser().resolve()
    existing = current_models_dir()
    default = existing or (cuss_paths.shared_data_dir() / "models")
    if not quiet and not existing and not yes:
        cli.say(cli.style("Where should model weights go?", "bold"))
        cli.say("FUK shares this folder, so nothing is downloaded twice. The audio models are "
                "6–45 GB; CLAP for Sound search is under 1 GB.")
    answer = cli.ask("Models folder", str(default), assume_yes=yes or bool(existing))
    return Path(answer).expanduser().resolve()


def write_configs(models_dir: Path, record) -> None:
    cfg = paths.CONFIG_DIR
    cfg.mkdir(parents=True, exist_ok=True)
    created = []
    for template in sorted(paths.TEMPLATES_DIR.glob("*.json")):
        live = cfg / template.name
        if live.exists():
            continue  # existing files are merged by update_configs below
        shutil.copyfile(template, live)
        # The reference copy beside the live file is also the base for the
        # next update's three-way merge (see update_configs).
        shutil.copyfile(template, live.with_name(live.name + ".template"))
        created.append(template.name)

    updates = update_configs()
    changed = {rel: ch for rel, ch in updates.items() if ch}
    detail = f"{cfg}"
    if created:
        detail += f" (created {', '.join(created)})"
    if changed:
        n = sum(len(ch) for ch in changed.values())
        detail += f" (updated {n} settings in {', '.join(changed)}; backups saved beside them)"
    record("Config", "ok", detail)

    set_models_dir(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    record("Models folder", "ok", str(models_dir))


def _user_owned(rel: str):
    """Keys that belong to the user in an existing config: never added,
    changed or removed by an update."""
    def owned(path: tuple[str, ...]) -> bool:
        if rel == "models.json":
            return len(path) >= 2 and path[-1] in ("enabled", "path")
        if rel == "defaults.json":
            return path in (("models_root",), ("library_roots",), ("index_dir",),
                            ("match", "source_roots"), ("match", "sessions_dir"),
                            ("generate", "outputs_dir"))
        return False
    return owned


def update_configs(*, dry_run: bool = False) -> dict:
    """Merge this version's templates into the existing live configs
    (cuss/configmerge.py). Returns {file name: [Change, ...]}."""
    from cuss.configmerge import update_file

    results = {}
    for template in sorted(paths.TEMPLATES_DIR.glob("*.json")):
        live = paths.CONFIG_DIR / template.name
        if not live.is_file():
            continue
        # A dev checkout's setup.sh kept its reference copies under this name
        # too, so an old checkout merges against the template it last saw.
        base = live.with_name(live.name + ".template")
        results[template.name] = update_file(live, template, base,
                                             user_owned=_user_owned(template.name),
                                             dry_run=dry_run)
    return results


def set_models_dir(models_dir: Path) -> None:
    """defaults.json models_root (what DAMMIT reads) and, when unset, the
    shared cuss.toml models_dir (what FUK's setup offers as its default)."""
    if not cuss_config.get("models_dir"):
        cuss_config.set("models_dir", str(models_dir))
    defaults = paths.CONFIG_DIR / "defaults.json"
    if not defaults.is_file():
        return
    text = defaults.read_text(encoding="utf-8")
    data = json.loads(text)
    if data.get("models_root") == str(models_dir):
        return
    # Edit the one line rather than re-serialising, so comment keys and the
    # user's layout survive.
    value = json.dumps(str(models_dir))
    new, n = re.subn(r'("models_root"\s*:\s*)"(?:[^"\\]|\\.)*"',
                     lambda m: m.group(1) + value, text, count=1)
    if n == 0 or json.loads(new).get("models_root") != str(models_dir):
        data["models_root"] = str(models_dir)
        new = json.dumps(data, indent=2) + "\n"
    defaults.write_text(new, encoding="utf-8")


def publish_settings(record) -> None:
    """DAMMIT's port in cuss.toml, so the Tauri shell (and FUK) find it."""
    if cuss_config.get("apps.dammit.port") is None:
        cuss_config.set("apps.dammit.port", DEFAULT_PORT)
    record("Shared settings", "ok", str(cuss_config.config_file()))
