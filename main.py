"""Sandbox entrypoint for predicted-options-all-week-01 (Python 3.13).

The make.fun sandbox is network-isolated with env_secrets: false. Its
whole job is to copy the bind receipt PREDICTED.json from the repository
root (/bot) to /output/PREDICTED.json, byte for byte, twice with
identical output. The live options bot (bot.py) runs on the entrant's
own machine against predicted.gg.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


def copy_bind_receipt(bot_dir: Path, output_dir: Path) -> Path:
    """Copy PREDICTED.json unchanged; raise OSError if it is missing."""
    output_dir.mkdir(parents=True, exist_ok=True)
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    shutil.copyfile(src, dst)
    return dst


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    try:
        dst = copy_bind_receipt(bot_dir, output_dir)
    except OSError as exc:
        print(f"PREDICTED.json could not be copied from {bot_dir}: {exc}",
              file=sys.stderr)
        return 1
    print(f"copied bind receipt to {dst} ({dst.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
