"""Sandbox entrypoint for Long Gamma Momentum (predicted-options-all-week-01).

The graded sandbox runs offline with no secrets, so this module has one
job: hand the signed predicted.gg bind receipt to the grader unchanged.
The live options bot is bot.py and runs on the entrant's own machine;
nothing here trades, connects, or reads any credential.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

RECEIPT_NAME = "PREDICTED.json"


def receipt_source() -> Path:
    """Locate the bind receipt in the bot directory the grader mounts."""
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    candidate = bot_dir / RECEIPT_NAME
    if candidate.is_file():
        return candidate
    return Path(__file__).resolve().parent / RECEIPT_NAME


def receipt_destination() -> Path:
    """Where the grader collects the receipt, /output unless overridden."""
    return Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")) / RECEIPT_NAME


def deliver() -> Path:
    source = receipt_source()
    if not source.is_file():
        raise SystemExit(f"bind receipt missing: {source}")
    destination = receipt_destination()
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Byte-for-byte copy: the receipt carries a signature over its exact
    # bytes, so it must never be parsed, reformatted, or re-serialized.
    shutil.copyfile(source, destination)
    if destination.read_bytes() != source.read_bytes():
        raise SystemExit("receipt copy differs from the signed original")
    return destination


def main() -> int:
    written = deliver()
    size = written.stat().st_size
    print(f"bind receipt delivered: {written} ({size} bytes, unchanged)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
