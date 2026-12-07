"""`dammit vendor sync|status|export` — the pinned upstream trees in dammit/vendor/.

For git checkouts, CI and the release build. End users never run this: the
release archive already contains the trees, checked out and patched. Pins live
in dammit/vendor_manifest.toml; patches in dammit/vendor/patches/.

**Standard library only.** One of the trees is `cuss` itself, so on a fresh
checkout this has to run before cuss exists: `dammit/cli/__init__.py`
dispatches `vendor` here before importing anything else, and
tests/test_installer.py checks this file imports nothing outside the stdlib.

Needs git. A missing tree is cloned at the pin and patched; an existing tree is
never touched, but a HEAD that doesn't match the pin is reported loudly — a
stale vendor tree produces bugs that look like DAMMIT bugs.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent.parent       # dammit/
VENDOR_DIR = PKG_DIR / "vendor"
MANIFEST = PKG_DIR / "vendor_manifest.toml"
PATCHES = VENDOR_DIR / "patches"


def _say(msg: str = "") -> None:
    print(msg, flush=True)


def ok(msg: str) -> None:
    _say(f"  ✓ {msg}")


def warn(msg: str) -> None:
    _say(f"  ! {msg}")


def fail(msg: str) -> None:
    print(f"  ✗ {msg}", file=sys.stderr, flush=True)


def load_manifest() -> dict[str, dict]:
    with open(MANIFEST, "rb") as f:
        return tomllib.load(f)


def build_parser(parser: argparse.ArgumentParser | None = None) -> argparse.ArgumentParser:
    p = parser or argparse.ArgumentParser(prog="dammit vendor")
    vsub = p.add_subparsers(dest="vendor_command", metavar="<sync|status|export>")

    sp = vsub.add_parser("sync", help="clone missing trees at their pins and patch them")
    sp.add_argument("names", nargs="*", help="only these trees")
    sp.set_defaults(func=cmd_sync)

    st = vsub.add_parser("status", help="pin vs HEAD, and whether patches are applied")
    st.set_defaults(func=cmd_status)

    ex = vsub.add_parser("export", help="copy tracked + patched files (no .git) for a release")
    ex.add_argument("dest", type=Path)
    ex.add_argument("--skip", nargs="*", default=[], help="trees to leave out")
    ex.set_defaults(func=cmd_export)

    p.set_defaults(func=cmd_status)
    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


def _git(*args: str, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)


def _patches_for(spec: dict) -> list[Path]:
    sub = spec.get("patches")
    if sub is None:
        return []
    return sorted((PATCHES / sub).glob("0*.patch"))


def cmd_sync(args) -> int:
    if not shutil.which("git"):
        fail("`dammit vendor sync` needs git. (Release installs don't — they ship the trees.)")
        return 1
    manifest = load_manifest()
    names = args.names or list(manifest)
    bad = [n for n in names if n not in manifest]
    if bad:
        fail(f"Not in vendor_manifest.toml: {', '.join(bad)}")
        return 2
    failed = False
    for name in names:
        spec = manifest[name]
        target = VENDOR_DIR / name
        sha = spec["sha"]
        if target.is_dir():
            head = _git("rev-parse", "HEAD", cwd=target, check=False).stdout.strip()
            if head == sha:
                ok(f"{name} at pinned {sha[:8]}")
            else:
                warn(f"{name} is at {head[:8] or 'unknown'} but the pin is {sha[:8]} — "
                     f"left untouched. To adopt the pin (discards local edits): "
                     f"git -C {target} fetch origin {sha} && git -C {target} checkout "
                     f"--detach {sha}")
            continue
        _say(f"→ Cloning {name} @ {sha[:8]}")
        try:
            _git("clone", "--quiet", spec["url"], str(target))
            _git("checkout", "--quiet", "--detach", sha, cwd=target)
        except subprocess.CalledProcessError as e:
            fail(f"{name}: git failed: {e.stderr.strip()}")
            failed = True
            continue
        for patch in _patches_for(spec):
            res = _git("apply", str(patch), cwd=target, check=False)
            if res.returncode:
                fail(f"{name}: {patch.name} did not apply: {res.stderr.strip()} "
                     f"(see dammit/vendor/patches/README.md)")
                failed = True
                break
            ok(f"  {patch.name}")
    return 1 if failed else 0


def cmd_status(args) -> int:
    for name, spec in load_manifest().items():
        target = VENDOR_DIR / name
        if not target.is_dir():
            warn(f"{name}: missing")
            continue
        head = _git("rev-parse", "HEAD", cwd=target, check=False).stdout.strip()
        pin = "at pin" if head == spec["sha"] else f"HEAD {head[:8]} ≠ pin {spec['sha'][:8]}"
        patches = _patches_for(spec)
        applied = sum(
            _git("apply", "--reverse", "--check", str(p), cwd=target, check=False).returncode == 0
            for p in patches)
        patch_txt = f", patches {applied}/{len(patches)}" if patches else ""
        (ok if head == spec["sha"] and applied == len(patches) else warn)(
            f"{name}: {pin}{patch_txt}")
    return 0


# Upstream demo material nothing runs (the same filter as FUK's export).
_EXPORT_SKIP_SUFFIXES = {".ipynb", ".mp4", ".mov", ".webm", ".gif"}
_EXPORT_SKIP_DIRS = {"notebooks", "docs"}


def _export_wanted(rel: str) -> bool:
    parts = Path(rel).parts
    if Path(rel).suffix.lower() in _EXPORT_SKIP_SUFFIXES:
        return False
    return not any(p in _EXPORT_SKIP_DIRS for p in parts[:-1])


def cmd_export(args) -> int:
    """Tracked files only (so local scratch and .git stay out), in their
    current — patched — state, minus demo material. Run after `sync`."""
    dest: Path = args.dest
    for name in load_manifest():
        if name in args.skip:
            continue
        src = VENDOR_DIR / name
        if not src.is_dir():
            fail(f"{name} missing — run `dammit vendor sync` first")
            return 1
        files = _git("ls-files", "-z", cwd=src).stdout.split("\0")
        count = 0
        for rel in filter(None, files):
            if not _export_wanted(rel):
                continue
            s = src / rel
            if not s.is_file():  # deleted in the working tree
                continue
            d = dest / name / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
            count += 1
        ok(f"{name}: {count} files")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
