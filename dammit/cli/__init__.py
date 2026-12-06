"""`dammit` — the one entry point for installing, checking and running DAMMIT.

    dammit setup            first-run: config, models folder, shared settings
    dammit run              start DAMMIT (built UI + backend on one port)
    dammit dev              Vite dev server + backend (contributors)
    dammit doctor           check every layer; --json for programs
    dammit models list|get  see and download model weights
    dammit config ...       show or change settings
    dammit vendor sync      clone + patch the pinned vendor trees (dev / CI)
    dammit update           update a release install in place

Every subcommand that reports status takes --json. That output is the
contract the future Tauri shell calls, so keep its keys stable. Same commands
and flags as FUK's `fuk` CLI.
"""

from __future__ import annotations

import argparse
import sys

from dammit import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dammit",
        description="DAMMIT: Diffusion Audio Matching, Mixing & Indexing Toolkit (part of CUSS)")
    parser.add_argument("--version", action="version", version=f"dammit {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    from dammit.cli import config_cmd, doctor, models, run, setup, update, vendor

    for module in (setup, run, doctor, models, config_cmd, update):
        module.register(sub)
    vendor.build_parser(sub.add_parser("vendor", help="pinned vendor trees (git checkouts / CI)"))
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # Never die on output: a Windows console or a redirect (Out-File) may not
    # be UTF-8, and a ✓ that can't be encoded shouldn't abort a command.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if argv[:1] == ["vendor"]:
        # Before anything imports cuss: on a fresh checkout cuss is one of the
        # trees this fetches.
        from dammit.cli import vendor
        return vendor.main(argv[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        # `dammit config show | head`: the reader left; that's not an error.
        import os

        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == "__main__":
    sys.exit(main())
