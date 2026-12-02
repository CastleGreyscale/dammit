"""The interface long-running core operations report through.

Core code (scanner, embedder, later the DiffSynth runners) never touches the
server's job dict directly. It receives a ``TaskContext`` and calls
``progress`` / ``log`` / ``check_cancel``. The server passes a context bound to
a job record; tests and CLI tools use the plain base class, which prints.
"""

from __future__ import annotations

from datetime import datetime


class JobCancelled(Exception):
    """Raised from ``check_cancel`` when the user cancels.

    The server matches on this class, not on the message.
    """


# FUK's runners raise GenerationCancelled; keep the name available so code
# ported from FUK in M2 works unchanged.
GenerationCancelled = JobCancelled


class TaskContext:
    def log(self, message: str, level: str = "info") -> None:
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{ts}] {message}")

    def progress(self, done: int, total: int, phase: str | None = None) -> None:
        pass

    def set_phase(self, phase: str) -> None:
        pass

    def cancelled(self) -> bool:
        return False

    def check_cancel(self) -> None:
        if self.cancelled():
            raise JobCancelled()
