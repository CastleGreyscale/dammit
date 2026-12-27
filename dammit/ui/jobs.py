"""Background jobs: records, progress, console capture, cancel, GPU lock.

Same contract as FUK's ``active_generations`` so the frontend hooks port
straight across: a POST creates a record and returns its id at once, the
work runs in a thread, ``GET /api/progress/{id}`` streams the record over SSE
whenever ``updated_at`` changes, and ``POST /api/cancel/{id}`` asks it to stop.

Record fields: id, type, status (queued | running | complete | failed |
cancelled), phase, progress (0..1), current_step, total_steps, outputs,
console_log [{line, level}], error, params, created_at, updated_at.

Differences from FUK, on purpose:
* Lives in its own module instead of inside a 4k-line server file.
* Console capture routes by *job* (a ContextVar set in the job's thread), so
  two concurrent jobs don't write into each other's console.
* ``status`` stays "running" while a cancel is in progress and becomes
  "cancelled" only when the thread has actually stopped, so the UI never
  starts new work on top of a job that is still tearing down.
* A real GPU lock: ``gpu=True`` jobs run one at a time.
* ``exclusive`` keys stop two jobs of a kind (scan + embed both write the
  catalog) from running at once.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import sys
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from datetime import datetime
from typing import Any

from dammit.core.gate import Gate
from dammit.core.task import JobCancelled, TaskContext

CONSOLE_MAX = 500
KEEP_FINISHED = 50

_current_job: ContextVar[str | None] = ContextVar("dammit_current_job", default=None)

_ansi_re = re.compile(r"\033\[[0-9;]*[A-Za-z]|\033\].*?\007")
# A tqdm bar after ANSI stripping, e.g. " 45%|████▌     | 9/20 [00:12<00:15,  1.31s/it]"
_tqdm_re = re.compile(r"^\s*(?:(?P<desc>.*?):\s*)?\d+%\|[^|]*\|\s*(?P<n>\d+)/(?P<total>\d+)\b")


class JobConflict(Exception):
    def __init__(self, job_id: str):
        super().__init__(job_id)
        self.job_id = job_id


class JobContext(TaskContext):
    """TaskContext bound to a job record."""

    def __init__(self, manager: JobManager, rec: dict[str, Any]):
        self.m = manager
        self.rec = rec

    def log(self, message: str, level: str = "info") -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {message}"
        self.m._append(self.rec, line, level)
        color = {"warning": "\033[93m", "error": "\033[91m", "success": "\033[92m"}.get(level, "")
        _REAL_STDOUT.write(f"{color}[{self.rec['type']}] {line}{chr(27) + '[0m' if color else ''}\n")
        _REAL_STDOUT.flush()

    def progress(self, done: int, total: int, phase: str | None = None) -> None:
        r = self.rec
        r["current_step"] = done
        r["total_steps"] = total
        r["progress"] = min(1.0, done / total) if total else 0.0
        if phase:
            r["phase"] = phase
        r["updated_at"] = time.time()

    def set_phase(self, phase: str) -> None:
        self.rec["phase"] = phase
        self.rec["updated_at"] = time.time()

    def cancelled(self) -> bool:
        return bool(self.rec.get("cancel_requested"))


class JobManager:
    def __init__(self, log=None, gate: Gate | None = None):
        # Held by gpu=True jobs: the models they use stay until they end.
        self.gate = gate or Gate()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.gpu_lock = threading.Lock()
        self._exclusive: dict[str, str] = {}
        self._lock = threading.Lock()
        self.log = log

    # ------------------------------------------------------------------ records
    def _append(self, rec: dict[str, Any], line: str, level: str) -> None:
        cl = rec["console_log"]
        if len(cl) >= CONSOLE_MAX:
            del cl[: CONSOLE_MAX - 400]
        cl.append({"line": line, "level": level})
        if rec.get("track_tqdm") and rec["status"] == "running":
            m = _tqdm_re.match(line)
            if m and int(m.group("total")) > 0:
                n, total = int(m.group("n")), int(m.group("total"))
                rec["current_step"], rec["total_steps"] = n, total
                rec["progress"] = min(1.0, n / total)
                rec["phase"] = (m.group("desc") or "").strip() or rec.get("phase")
        rec["updated_at"] = time.time()

    def append_current(self, line: str, level: str) -> None:
        jid = _current_job.get()
        if jid and jid in self.jobs:
            self._append(self.jobs[jid], line, level)

    def get(self, job_id: str) -> dict[str, Any] | None:
        return self.jobs.get(job_id)

    def list(self, job_type: str | None = None) -> list[dict[str, Any]]:
        out = [
            {k: v for k, v in r.items() if k != "console_log"}
            for r in self.jobs.values()
            if job_type is None or r["type"] == job_type
        ]
        return sorted(out, key=lambda r: r["created_at"], reverse=True)

    def running(self, exclusive: str) -> str | None:
        return self._exclusive.get(exclusive)

    def _prune(self) -> None:
        done = [r for r in self.jobs.values()
                if r["status"] in ("complete", "failed", "cancelled")]
        done.sort(key=lambda r: r["updated_at"])
        for r in done[: max(0, len(done) - KEEP_FINISHED)]:
            self.jobs.pop(r["id"], None)

    # ------------------------------------------------------------------ run
    def start(
        self,
        job_type: str,
        fn: Callable[[JobContext], dict[str, Any] | None],
        *,
        params: dict[str, Any] | None = None,
        gpu: bool = False,
        exclusive: str | None = None,
        track_tqdm: bool = False,
    ) -> str:
        """Create a job and run ``fn(ctx)`` in a worker thread. Call from async code."""
        with self._lock:
            if exclusive and exclusive in self._exclusive:
                raise JobConflict(self._exclusive[exclusive])
            job_id = str(uuid.uuid4())
            now = time.time()
            rec: dict[str, Any] = {
                "id": job_id, "type": job_type, "status": "queued", "phase": "queued",
                "progress": 0.0, "current_step": 0, "total_steps": 0, "outputs": {},
                "console_log": [], "error": None, "params": params or {},
                "created_at": now, "updated_at": now, "track_tqdm": track_tqdm,
            }
            self.jobs[job_id] = rec
            if exclusive:
                self._exclusive[exclusive] = job_id
            self._prune()
        loop = asyncio.get_running_loop()
        loop.create_task(asyncio.to_thread(self._run, rec, fn, gpu, exclusive))
        return job_id

    def _run(self, rec: dict[str, Any], fn, gpu: bool, exclusive: str | None) -> None:
        token = _current_job.set(rec["id"])
        ctx = JobContext(self, rec)
        have_gpu = False
        t0 = time.monotonic()
        try:
            if gpu:
                ctx.set_phase("waiting for GPU")
                while not self.gpu_lock.acquire(timeout=0.5):
                    ctx.check_cancel()
                have_gpu = True
            rec["status"] = "running"
            ctx.set_phase("starting")
            with self.gate.use() if gpu else contextlib.nullcontext():
                result = fn(ctx)
            rec["outputs"] = result or {}
            rec["progress"] = 1.0
            rec["phase"] = "complete"
            rec["status"] = "complete"
        except JobCancelled:
            rec["phase"] = "cancelled"
            rec["status"] = "cancelled"
            ctx.log("Cancelled", "warning")
        except Exception as e:  # noqa: BLE001 - surfaced to the UI
            rec["error"] = f"{type(e).__name__}: {e}"
            rec["phase"] = "failed"
            for line in traceback.format_exc().rstrip().splitlines():
                self._append(rec, line, "error")
            _REAL_STDERR.write(traceback.format_exc())
            rec["status"] = "failed"
        finally:
            if have_gpu:
                self.gpu_lock.release()
            if exclusive and self._exclusive.get(exclusive) == rec["id"]:
                self._exclusive.pop(exclusive, None)
            rec["elapsed"] = round(time.monotonic() - t0, 2)
            rec["updated_at"] = time.time()
            _current_job.reset(token)

    def cancel(self, job_id: str) -> bool:
        rec = self.jobs.get(job_id)
        if rec is None or rec["status"] in ("complete", "failed", "cancelled"):
            return False
        rec["cancel_requested"] = True
        rec["phase"] = "cancelling"
        rec["updated_at"] = time.time()
        return True


# ---------------------------------------------------------------------------
# stdout / stderr capture
# ---------------------------------------------------------------------------

_REAL_STDOUT = sys.__stdout__
_REAL_STDERR = sys.__stderr__
# A log line must never fail a job. A Windows console without UTF-8 mode is
# cp1252, and "→" in a job's log raised UnicodeEncodeError mid-export (found by
# CI). Unencodable characters print as "?" instead; the job record keeps them.
for _stream in (_REAL_STDOUT, _REAL_STDERR):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(errors="replace")
        except (OSError, ValueError):
            pass


class _TeeStream:
    """Writes through to the terminal and, inside a job thread, into that job's console.

    tqdm redraws with '\\r'; only the latest segment of a redraw is kept.
    """

    def __init__(self, original, manager: JobManager, level: str):
        self.original = original
        self.m = manager
        self.level = level
        self._buf: dict[str, str] = {}
        self._last: dict[str, str] = {}

    @staticmethod
    def _clean(text: str) -> str:
        return _ansi_re.sub("", text).replace("\r", "").strip()

    def write(self, text: str) -> int:
        self.original.write(text)
        jid = _current_job.get()
        if not text or not jid:
            return len(text or "")
        buf = self._buf.get(jid, "") + text
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            self._emit(jid, self._clean(line.split("\r")[-1]), self.level)
        if "\r" in buf:
            parts = buf.split("\r")
            buf = parts[-1]
            self._emit(jid, self._clean(parts[-2] if not parts[-1] else parts[-1]), "progress")
        self._buf[jid] = buf
        return len(text)

    def _emit(self, jid: str, line: str, level: str) -> None:
        if line and line != self._last.get(jid):
            self._last[jid] = line
            self.m.append_current(line, level)

    def flush(self) -> None:
        self.original.flush()

    def fileno(self) -> int:
        return self.original.fileno()

    def isatty(self) -> bool:
        return getattr(self.original, "isatty", lambda: False)()

    def writable(self) -> bool:
        return True

    def readable(self) -> bool:
        return False

    def seekable(self) -> bool:
        return False


def install_output_capture(manager: JobManager) -> None:
    if not isinstance(sys.stdout, _TeeStream):
        sys.stdout = _TeeStream(_REAL_STDOUT, manager, "info")
    if not isinstance(sys.stderr, _TeeStream):
        sys.stderr = _TeeStream(_REAL_STDERR, manager, "warning")
