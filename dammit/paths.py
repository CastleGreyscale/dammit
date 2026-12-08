"""DAMMIT's folders, resolved through cuss.paths.

Import the constants from here instead of building `Path(__file__).parent...`
chains. Resolution order (env → cuss.toml → legacy in-repo → platform default)
is documented in cuss/paths.py; the legacy entries below are where a git
checkout kept things (dammit/config and dammit/ui/data, symlinks into the
private dammitData repo on a dev machine), so existing checkouts carry on
unchanged.

Env overrides: DAMMIT_CONFIG_DIR, DAMMIT_DATA_DIR (tests, pods, throwaway
servers). Values are resolved once at import, so set them before starting.
"""

from __future__ import annotations

from pathlib import Path

from cuss.paths import AppPaths

PACKAGE_DIR = Path(__file__).resolve().parent   # dammit/
REPO_ROOT = PACKAGE_DIR.parent

RESOURCES_DIR = PACKAGE_DIR / "resources"
UCS_CSV = RESOURCES_DIR / "ucs" / "ucs_v8_2_1.csv"

VENDOR_DIR = PACKAGE_DIR / "vendor"
UI_DIR = PACKAGE_DIR / "ui"
DIST_DIR = UI_DIR / "dist"
TEMPLATES_DIR = PACKAGE_DIR / "config_templates"

APP = AppPaths(
    "dammit",
    legacy={
        "config": PACKAGE_DIR / "config",
        "data": UI_DIR / "data",
    },
)

CONFIG_DIR = APP.config_dir   # defaults.json, models.json
DATA_DIR = APP.data_dir       # index (catalog, vectors, peaks), generations, matches, uploads


def models_root() -> Path:
    """Where model weights live: defaults.json `models_root` → cuss.toml
    `models_dir` (shared with FUK) → <cuss data>/models."""
    from cuss import config
    from cuss.paths import shared_data_dir

    from dammit.core.config import load_defaults

    root = load_defaults().get("models_root")
    if root:
        return Path(root).expanduser()
    shared = config.get("models_dir")
    if shared:
        return Path(shared).expanduser()
    return shared_data_dir() / "models"


def fuk_project_cache_dirs() -> list[Path]:
    """Render folders of the FUK projects opened most recently, newest first.

    FUK publishes them in cuss.toml ([apps.fuk] project_cache_dirs) whenever a
    project is opened: a render made inside a project lands in that project's
    own cache, not in FUK's project-less one, so Match needs both."""
    from cuss import config

    dirs = config.get("apps.fuk.project_cache_dirs") or []
    return [Path(d).expanduser() for d in dirs if isinstance(d, str) and d]


def fuk_cache_dir() -> Path:
    """FUK's project-less generations, which Match scans by default.

    cuss.toml [apps.fuk] cache_dir (FUK publishes it on setup, wherever FUK
    lives) → FUK's platform default. No guessing at checkout locations."""
    from cuss import config

    published = config.get("apps.fuk.cache_dir")
    if published:
        return Path(published).expanduser()
    return AppPaths("fuk").resolve("cache")
