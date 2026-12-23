#!/usr/bin/env python3
"""Harbor Quality Momentum — entrypoint for make.fun predicted-stocks-week-01.

The verifier only needs one deterministic artifact: PREDICTED.json, the
binding receipt produced by bind.py and committed in this repo. This script
copies that file, byte for byte, from the bot directory into the output
directory. No network, no parsing, no transformation — identical bytes in,
identical bytes out, on every run.

Environment:
    MAKEFUN_BOT_DIR     source directory      (default: /bot)
    MAKEFUN_OUTPUT_DIR  destination directory (default: /output)
"""

import os
import shutil
import sys


def main() -> int:
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", "/bot")
    output_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")

    source = os.path.join(bot_dir, "PREDICTED.json")
    destination = os.path.join(output_dir, "PREDICTED.json")

    try:
        if not os.path.isfile(source):
            print(f"error: {source} not found", file=sys.stderr)
            return 1
        os.makedirs(output_dir, exist_ok=True)
        # copyfile moves raw bytes only; metadata is deliberately not copied
        # so repeated runs produce byte-identical output.
        shutil.copyfile(source, destination)
    except OSError as exc:
        print(f"error: could not copy {source} -> {destination}: {exc}",
              file=sys.stderr)
        return 1

    print(f"copied {source} -> {destination} ({os.path.getsize(destination)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
