"""Terminal logging with timestamps and categories (same API as FUK's FukLogger).

Writes to the *real* stdout, never through the job output capture, so a line
logged inside a job isn't appended to the job console twice. Jobs log to
their console through ``JobContext.log``.
"""

from __future__ import annotations

import sys
from datetime import datetime
from typing import Any

_REAL_STDOUT = sys.__stdout__


class DammitLogger:
    COLORS = {
        "header": "\033[95m",
        "blue": "\033[94m",
        "cyan": "\033[96m",
        "green": "\033[92m",
        "yellow": "\033[93m",
        "red": "\033[91m",
        "bold": "\033[1m",
        "end": "\033[0m",
    }

    @staticmethod
    def timestamp() -> str:
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]

    @classmethod
    def _out(cls, text: str) -> None:
        _REAL_STDOUT.write(text + "\n")
        _REAL_STDOUT.flush()

    @classmethod
    def header(cls, title: str, char: str = "=") -> None:
        line = char * 70
        c = cls.COLORS
        cls._out(f"\n{c['cyan']}{line}\n  {title}\n{line}{c['end']}\n")

    @classmethod
    def section(cls, title: str) -> None:
        cls._out(f"\n{cls.COLORS['blue']}--- {title} ---{cls.COLORS['end']}")

    @classmethod
    def info(cls, category: str, message: str) -> None:
        c = cls.COLORS
        cls._out(f"{c['cyan']}[{cls.timestamp()}]{c['end']} [{category}] {message}")

    @classmethod
    def success(cls, category: str, message: str) -> None:
        cls._out(f"{cls.COLORS['green']}[{cls.timestamp()}] OK [{category}] {message}"
                 f"{cls.COLORS['end']}")

    @classmethod
    def warning(cls, category: str, message: str) -> None:
        cls._out(f"{cls.COLORS['yellow']}[{cls.timestamp()}] WARN [{category}] {message}"
                 f"{cls.COLORS['end']}")

    @classmethod
    def error(cls, category: str, message: str) -> None:
        cls._out(f"{cls.COLORS['red']}[{cls.timestamp()}] ERROR [{category}] {message}"
                 f"{cls.COLORS['end']}")

    @classmethod
    def params(cls, title: str, params: dict[str, Any]) -> None:
        cls._out(f"\n{cls.COLORS['yellow']}  {title}:{cls.COLORS['end']}")
        for k, v in params.items():
            s = str(v)
            cls._out(f"    {k}: {s[:77] + '...' if len(s) > 80 else s}")


log = DammitLogger
