"""UI stylesheet conventions."""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_css_spacing_uses_the_scale():
    """Padding, margin and gap use the spacing tokens, not hard-coded values.

    Fix with `python dammit/ui/tools/spacing_sweep.py dammit/ui/src/styles --write`.
    """
    r = subprocess.run(
        [sys.executable, str(REPO / "dammit/ui/tools/spacing_sweep.py"),
         str(REPO / "dammit/ui/src/styles"), "--check"],
        capture_output=True, text=True, check=False,
    )
    assert r.returncode == 0, r.stdout
