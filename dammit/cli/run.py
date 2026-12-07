"""`dammit run` (users) and `dammit dev` (contributors). Same as FUK's.

run  The backend serves the built UI (dammit/ui/dist) on one port. No Node.
     With --json it prints one line per lifecycle event — {"event":"ready",
     "url":...} once /health answers — which is how the Tauri shell will know
     when to show its window.
dev  What start.sh did: backend + Vite dev server with hot reload.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser

from cuss import cli
from cuss.serve import next_free_port, port_free

from dammit import paths
from dammit.cli.doctor import port as configured_port

VITE_PORT = 3001   # FUK's is 3000


def register(sub) -> None:
    for name, helptext, func in (("run", "start DAMMIT", cmd_run),
                                 ("dev", "backend + Vite dev server (hot reload)", cmd_dev)):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--port", type=int, help="backend port (default: cuss.toml or 8001)")
        p.add_argument("--lan", action="store_true",
                       help="listen on all interfaces. DAMMIT has no login and serves your "
                            "library's files: only on a network you trust")
        if name == "run":
            p.add_argument("--no-browser", action="store_true", help="don't open a browser")
            p.add_argument("--json", action="store_true", help="lifecycle events as JSON lines")
        p.set_defaults(func=func)


def _event(args, event: str, **fields) -> None:
    if getattr(args, "json", False):
        print(json.dumps({"event": event, **fields}), flush=True)


def _error(args, msg: str) -> None:
    _event(args, "error", message=msg) if getattr(args, "json", False) else cli.fail(msg)


def _preflight(args) -> int | None:
    """Exit code if DAMMIT can't start, else None."""
    cfg = paths.CONFIG_DIR
    if not (cfg / "defaults.json").is_file():
        _error(args, f"No DAMMIT config in {cfg}. Run `dammit setup` first.")
        return 1
    return None


def _pick_port(args) -> int | None:
    port = args.port or configured_port()
    if port_free(port):
        return port
    alt = next_free_port(port + 1)
    _error(args, f"Port {port} is in use — is DAMMIT already running? "
                 + (f"Try `dammit {args.command} --port {alt}`." if alt else ""))
    return None


def _wait_healthy(port: int, proc: subprocess.Popen, timeout: float = 600) -> bool:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/health"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _raise_interrupt(signum, frame):
    raise KeyboardInterrupt


def _start_backend(args, port: int, *, serve_ui: bool) -> subprocess.Popen:
    env = os.environ.copy()
    env["DAMMIT_PORT"] = str(port)
    env["DAMMIT_SERVE_UI"] = "1" if serve_ui else "0"
    env["PYTHONUNBUFFERED"] = "1"
    # UTF-8 mode: configs and library metadata are read with plain open(); on
    # Windows that defaults to cp1252 (FUK showed "—" as "â€”" before this).
    env["PYTHONUTF8"] = "1"
    if args.lan:
        env["DAMMIT_HOST"] = "0.0.0.0"
    # The server exits by itself if this process disappears without cleaning
    # up (SIGKILL, a closed terminal) — see _watch_parent in the server.
    env["DAMMIT_PARENT_PID"] = str(os.getpid())
    # SIGTERM (how a supervisor such as the Tauri shell stops us) and, on
    # Windows, Ctrl+Break (how a parent stops a console process group) take
    # the same orderly path as Ctrl+C. Python's default for SIGBREAK is to
    # exit on the spot, which left the server running until the watchdog
    # noticed, still holding the catalog open (found by Windows CI).
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _raise_interrupt)
    kwargs = {}
    if sys.platform == "win32":
        # Own process group, so Ctrl+C in this console reaches us first and we
        # shut the server down in order rather than both dying at once.
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen([sys.executable, "-m", "dammit.ui.dammit_web_server"],
                            cwd=str(paths.REPO_ROOT), env=env, **kwargs)


def _wait_interruptibly(proc: subprocess.Popen) -> int:
    """proc.wait(), but Ctrl+C still gets through: on Windows a timeout-less
    wait blocks where Python can't deliver KeyboardInterrupt."""
    while True:
        try:
            return proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            continue


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            proc.terminate()
        proc.wait(timeout=15)
    except Exception:
        proc.kill()


def cmd_run(args) -> int:
    if (rc := _preflight(args)) is not None:
        return rc
    if not (paths.DIST_DIR / "index.html").is_file():
        _error(args, "The built UI is missing (dammit/ui/dist). Release installs include it; "
                     "in a git checkout run `cd dammit/ui && bun run build`, or use `dammit dev`.")
        return 1
    port = _pick_port(args)
    if port is None:
        return 1

    url = f"http://127.0.0.1:{port}"
    if not args.json:
        cli.step(f"Starting DAMMIT on {url}")
    _event(args, "starting", port=port)
    proc = _start_backend(args, port, serve_ui=True)
    try:
        if not _wait_healthy(port, proc):
            _event(args, "error", message="backend exited during startup", code=proc.poll())
            if not args.json:
                cli.fail("DAMMIT stopped during startup — see the log above. `dammit doctor` "
                         "checks the usual causes.")
            _stop(proc)
            return 1
        _event(args, "ready", url=url, port=port, pid=proc.pid)
        if not args.json:
            cli.ok(f"DAMMIT is running at {cli.style(url, 'bold')}  (Ctrl+C to stop)")
        if not args.no_browser:
            webbrowser.open(url)
        return _wait_interruptibly(proc)
    except KeyboardInterrupt:
        return 0
    finally:
        _stop(proc)
        _event(args, "stopped")


def cmd_dev(args) -> int:
    if (rc := _preflight(args)) is not None:
        return rc
    port = _pick_port(args)
    if port is None:
        return 1
    runner = shutil.which("bun") or shutil.which("npm")
    if not runner:
        cli.fail("`dammit dev` needs bun (or npm) for the Vite dev server. `dammit run` doesn't.")
        return 1
    if not (paths.UI_DIR / "node_modules").is_dir():
        cli.step("Installing frontend packages")
        subprocess.run([runner, "install"], cwd=paths.UI_DIR, check=True)

    backend = _start_backend(args, port, serve_ui=False)
    try:
        cli.step(f"Waiting for the backend on :{port}")
        if not _wait_healthy(port, backend):
            cli.fail("Backend stopped during startup — see the log above.")
            return 1
        cli.ok(f"Backend up; starting Vite on http://127.0.0.1:{VITE_PORT}")
        vite_cmd = [runner, "run", "dev"] + (["--", "--host"] if args.lan else [])
        env = os.environ.copy()
        env["DAMMIT_PORT"] = str(port)  # vite.config.js proxies /api here
        return subprocess.call(vite_cmd, cwd=paths.UI_DIR, env=env)
    except KeyboardInterrupt:
        return 0
    finally:
        _stop(backend)
