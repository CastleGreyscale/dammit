"""End-to-end install smoke test: setup → run → UI and API answer → clean stop.

    uv run python tests/smoke_install.py

Not collected by pytest (it starts the real server). CI runs it on Linux and
Windows runners, which have no GPU: it proves the server boots and serves on
each OS — the class of bug that broke FUK on Windows before (os.getuid at import) —
not that generation works. All folders are temporary.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PORT = int(os.environ.get("SMOKE_PORT", "8798"))


def _port_open(port: int) -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def dammit(*args: str, env: dict, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "dammit.cli", *args], env=env, text=True,
                          capture_output=True, check=False, **kw)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        env = os.environ.copy()
        env.update(CUSS_CONFIG_DIR=str(Path(tmp) / "cfg"), CUSS_DATA_DIR=str(Path(tmp) / "data"))
        # A checkout may carry legacy in-repo folders; point DAMMIT away from them.
        env["DAMMIT_CONFIG_DIR"] = str(Path(tmp) / "cfg" / "dammit")
        env["DAMMIT_DATA_DIR"] = str(Path(tmp) / "data" / "dammit")

        setup = dammit("setup", "--yes", "--json", env=env, timeout=600)
        print(setup.stderr[-2000:], file=sys.stderr)
        summary = json.loads(setup.stdout)
        failed = [s for s in summary["steps"] if s["status"] == "fail"]
        assert not failed, failed
        print("setup ok:", [s["step"] for s in summary["steps"]])

        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen(
            [sys.executable, "-m", "dammit.cli", "run", "--port", str(PORT), "--no-browser", "--json"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kwargs)
        ready = None
        log = []
        deadline = time.monotonic() + 900
        try:
            for line in proc.stdout:
                log.append(line)
                if line.startswith("{"):
                    event = json.loads(line)
                    if event["event"] == "ready":
                        ready = event
                        break
                    if event["event"] == "error":
                        break
                if time.monotonic() > deadline:
                    break
            if not ready:
                print("".join(log[-80:]), file=sys.stderr)
                raise SystemExit("server never became ready")

            base = ready["url"]
            for path, expect in (("/health", "application/json"), ("/", "text/html"),
                                 ("/api/config/defaults", "application/json")):
                with urllib.request.urlopen(base + path, timeout=30) as r:
                    assert r.status == 200, (path, r.status)
                    assert expect in r.headers.get("Content-Type", ""), (path, r.headers)
                print(f"GET {path}: 200")
        finally:
            if proc.poll() is None:
                if sys.platform == "win32":
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    proc.kill()
            # Stopping `dammit run` must stop its server too: until it does,
            # Windows can't delete the catalog it holds open.
            deadline = time.monotonic() + 20
            while _port_open(PORT):
                if time.monotonic() > deadline:
                    raise SystemExit(f"server still listening on {PORT} after `dammit run` stopped")
                time.sleep(0.5)
    print("smoke ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
