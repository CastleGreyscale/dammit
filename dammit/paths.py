"""Filesystem anchors.

Everything is resolved relative to the package so the server can be started
from any working directory. ``config`` and ``ui/data`` are symlinks into the
private dammitData repo on a development machine (FUK does the same with
fukData), and plain directories on a fresh clone.
"""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent

# DAMMIT_CONFIG_DIR / DAMMIT_DATA_DIR let tests and pods relocate both
# without touching the symlinks.
CONFIG_DIR = Path(os.environ.get("DAMMIT_CONFIG_DIR", PACKAGE_DIR / "config"))
DATA_DIR = Path(os.environ.get("DAMMIT_DATA_DIR", PACKAGE_DIR / "ui" / "data"))

RESOURCES_DIR = PACKAGE_DIR / "resources"
UCS_CSV = RESOURCES_DIR / "ucs" / "ucs_v8_2_1.csv"

VENDOR_DIR = PACKAGE_DIR / "vendor"
UI_DIR = PACKAGE_DIR / "ui"
