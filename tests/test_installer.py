"""Installer / CUSS layer tests. No GPU, no network, no real user folders:
conftest.py points every DAMMIT_* and CUSS_* folder at a temp dir."""

from __future__ import annotations

import ast
import json
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PKG = REPO / "dammit"


def test_vendor_command_is_stdlib_only():
    """`dammit vendor sync` fetches cuss, so it must run before cuss exists."""
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    tree = ast.parse((PKG / "cli" / "vendor.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= stdlib, imported - stdlib


def test_vendor_dispatch_happens_before_cuss_import():
    src = (PKG / "cli" / "__init__.py").read_text(encoding="utf-8")
    assert src.index('if argv[:1] == ["vendor"]') < src.index("build_parser()\n    args")
    assert "import cuss" not in src and "from cuss" not in src


def test_vendor_manifest_shape():
    manifest = tomllib.loads((PKG / "vendor_manifest.toml").read_text(encoding="utf-8"))
    assert set(manifest) == {"DiffSynth-Studio", "cuss"}
    for name, spec in manifest.items():
        assert spec["url"].startswith("https://"), name
        assert len(spec["sha"]) == 40, name
    py = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    sources = py["tool"]["uv"]["sources"]
    assert sources["cuss"]["path"] == "dammit/vendor/cuss"
    assert sources["diffsynth"]["path"] == "dammit/vendor/DiffSynth-Studio"


def test_templates_are_valid_and_impersonal():
    for f in (PKG / "config_templates").glob("*.json"):
        text = f.read_text(encoding="utf-8")
        json.loads(text)
        assert "/home/" not in text and "C:\\\\Users" not in text, f.name


def test_install_ps1_is_ascii():
    """Windows PowerShell 5.1 reads a BOM-less script as cp1252: one em dash
    and `irm | iex` fails to parse (FUK hit this)."""
    text = (REPO / "install" / "install.ps1").read_text(encoding="utf-8")
    assert all(ord(c) < 128 for c in text), [c for c in text if ord(c) >= 128][:5]


def test_windows_launcher_template():
    """install.ps1 fills install/launcher.cmd in from the release; both it and
    check_python.ps1 run under cp1252 Windows tools, and the app has to run on
    the last line so the launcher's exit code is the app's. Same files as FUK's."""
    for name in ("launcher.cmd", "check_python.ps1"):
        data = (REPO / "install" / name).read_bytes()
        assert all(b < 128 for b in data), f"non-ASCII bytes in install/{name}"
    lines = (REPO / "install" / "launcher.cmd").read_text().strip().splitlines()
    assert lines[-1] == '"@DEST@\\.venv\\Scripts\\python.exe" -m @MODULE@.cli %*'
    assert "check_python.ps1" in lines[-2] and "exit /b 1" in lines[-2]
    assert "'install\\launcher.cmd'" in (REPO / "install" / "install.ps1").read_text()


def test_lockfile_hashes_are_all_or_nothing():
    """The PyTorch index publishes hashes for some wheels and not others; uv
    then checks a Windows wheel against the Linux ones' hashes and fails."""
    lock = tomllib.loads((REPO / "uv.lock").read_text(encoding="utf-8"))
    partial = [f"{p['name']} {p.get('version')}" for p in lock["package"]
               if p.get("wheels") and 0 < sum("hash" in w for w in p["wheels"]) < len(p["wheels"])]
    assert not partial, f"fill in the missing wheel hashes: {partial}"


def test_no_hard_coded_home_paths_in_code():
    hits = []
    for f in PKG.rglob("*.py"):
        if "vendor" in f.relative_to(PKG).parts:
            continue
        if "/home/brad" in f.read_text(encoding="utf-8"):
            hits.append(str(f.relative_to(REPO)))
    assert not hits, hits


def _setup_record():
    steps = []
    return steps, lambda step, status, detail="": steps.append((step, status, detail))


def test_setup_writes_configs_then_merges_updates(tmp_path):
    from dammit import paths
    from dammit.cli import setup

    _steps, record = _setup_record()
    models = tmp_path / "models"
    setup.write_configs(models, record)
    defaults = json.loads((paths.CONFIG_DIR / "defaults.json").read_text(encoding="utf-8"))
    assert defaults["models_root"] == str(models)
    assert (paths.CONFIG_DIR / "defaults.json.template").is_file()

    # The user customises one setting and points at a library; an update
    # that adds a key must keep both.
    defaults["search"]["default_limit"] = 50
    defaults["library_roots"] = [{"path": "/mnt/sfx", "label": "SFX"}]
    (paths.CONFIG_DIR / "defaults.json").write_text(json.dumps(defaults), encoding="utf-8")
    base = paths.CONFIG_DIR / "defaults.json.template"
    stale = json.loads(base.read_text(encoding="utf-8"))
    del stale["ui"]                       # pretend the last template had no ui section
    base.write_text(json.dumps(stale), encoding="utf-8")
    del defaults["ui"]
    (paths.CONFIG_DIR / "defaults.json").write_text(json.dumps(defaults), encoding="utf-8")

    changes = setup.update_configs()["defaults.json"]
    assert any(c.kind == "added" and c.path == ("ui",) for c in changes)
    after = json.loads((paths.CONFIG_DIR / "defaults.json").read_text(encoding="utf-8"))
    assert after["search"]["default_limit"] == 50
    assert after["library_roots"] == [{"path": "/mnt/sfx", "label": "SFX"}]
    assert after["ui"]["prompt_font_px"] == 14


def test_fuk_cache_dir_follows_cuss_toml(tmp_path):
    from cuss import config

    from dammit import paths

    config.set("apps.fuk.cache_dir", str(tmp_path / "fukcache"))
    try:
        assert paths.fuk_cache_dir() == tmp_path / "fukcache"
        from dammit.core.match.media import default_source_roots

        assert default_source_roots() == [str(tmp_path / "fukcache")]
    finally:
        config.set("apps.fuk.cache_dir", None)


def test_doctor_runs_without_gpu_or_models():
    from cuss import doctor as d

    from dammit.cli.doctor import run_checks

    results = run_checks(gpu=False)
    ids = {r.id for r in results}
    assert {"dammit.config", "dammit.models.clap", "dammit.frontend"} & ids
    assert all(r.status in (d.PASS, d.WARN, d.FAIL, d.SKIP) for r in results)


def test_update_reads_a_record_with_a_bom(tmp_path, monkeypatch):
    """install.ps1 up to 0.1.4 wrote .cuss-install.json with Windows
    PowerShell 5.1's `Set-Content -Encoding UTF8`, which starts it with a BOM;
    `dammit update` must still read those installs' records."""
    import argparse
    import json as _json

    from dammit.cli import update

    marker = tmp_path / ".cuss-install.json"
    marker.write_bytes(b"\xef\xbb\xbf" + _json.dumps({
        "app": "dammit", "version": "0.0.1", "install_root": str(tmp_path),
        "cuda_extra": "cu132", "installer_url": "https://example.invalid/install.sh",
    }).encode())
    monkeypatch.setattr(update, "MARKER", marker)
    calls = []
    monkeypatch.setattr(update.sys, "platform", "linux")
    monkeypatch.setattr(update.subprocess, "call", lambda cmd, env: calls.append(env) or 0)
    assert update.cmd_update(argparse.Namespace(target=None)) == 0
    assert calls and calls[0]["CUSS_INSTALL_ROOT"] == str(tmp_path)
    assert calls[0]["DAMMIT_CUDA"] == "cu132"
