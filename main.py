#!/usr/bin/env python3
"""Copy PREDICTED.json from the bot directory to the output directory.

Standard library only, no network access. The copy is byte-identical
and atomic: bytes are staged in a temporary file inside the output
directory and then moved into place with os.replace.

Environment:
    MAKEFUN_BOT_DIR     source directory      (default: /bot)
    MAKEFUN_OUTPUT_DIR  destination directory (default: /output)
"""

import os
import sys
import tempfile


def fail(message):
    print(f"main.py: {message}", file=sys.stderr)
    return 1


def main():
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", "/bot")
    output_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    source = os.path.join(bot_dir, "PREDICTED.json")
    destination = os.path.join(output_dir, "PREDICTED.json")

    try:
        with open(source, "rb") as handle:
            payload = handle.read()
    except OSError as exc:
        return fail(f"cannot read {source}: {exc}")

    # Validate the receipt structure before writing anything, but keep
    # the original bytes untouched so the output stays byte-identical.
    import json

    try:
        parsed = json.loads(payload)
    except (ValueError, UnicodeDecodeError) as exc:
        return fail(f"{source} is not valid JSON: {exc}")
    if not isinstance(parsed, dict):
        return fail(f"{source} must contain a JSON object")
    missing = [key for key in ("handle", "order", "receipt") if key not in parsed]
    if missing:
        return fail(f"{source} is missing required key(s): {', '.join(missing)}")

    try:
        os.makedirs(output_dir, exist_ok=True)
    except OSError as exc:
        return fail(f"cannot create output directory {output_dir}: {exc}")

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=output_dir, prefix=".PREDICTED.", suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = tmp.name
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, destination)
        tmp_path = None
    except OSError as exc:
        return fail(f"cannot write {destination}: {exc}")
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    print(f"wrote {destination} ({len(payload)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
