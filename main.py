#!/usr/bin/env python3
"""Copy PREDICTED.json to the output directory, byte-identically.

The grader runs this as ``python3 -P -s /bot/main.py`` in a
network-isolated environment.  The source file lives in
MAKEFUN_BOT_DIR (default /bot) and must land in MAKEFUN_OUTPUT_DIR
(default /output) as PREDICTED.json with mode 0644.

Validation happens before anything is written, and the copy is
atomic: bytes go to a staging temp file in the output directory,
which is then renamed over the destination with os.replace.
"""

import json
import os
import sys
import tempfile


def fail(message):
    print(f"error: {message}", file=sys.stderr)
    return 1


MAX_ENTRY_BYTES = 16384


def validate(data):
    """Return an error string if *data* is not a valid entry, else None."""
    if not data:
        return "PREDICTED.json is empty"
    if len(data) > MAX_ENTRY_BYTES:
        return (
            f"PREDICTED.json is {len(data)} bytes, "
            f"over the {MAX_ENTRY_BYTES}-byte kit limit"
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        return f"PREDICTED.json is not valid UTF-8: {exc}"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return f"PREDICTED.json is not valid JSON: {exc}"
    if not isinstance(parsed, dict):
        return "PREDICTED.json must be a JSON object"

    handle = parsed.get("handle")
    if not isinstance(handle, str) or not handle.strip():
        return "PREDICTED.json handle must be a non-empty string"

    if not isinstance(parsed.get("order"), dict):
        return "PREDICTED.json order must be an object"

    receipt = parsed.get("receipt")
    if not isinstance(receipt, dict):
        return "PREDICTED.json receipt must be an object"
    version = receipt.get("version")
    # bool is a subclass of int; reject it explicitly.
    if not isinstance(version, int) or isinstance(version, bool):
        return "PREDICTED.json receipt.version must be an integer"
    if "signature" not in receipt or receipt["signature"] in (None, ""):
        return "PREDICTED.json receipt.signature is missing"

    return None


def main():
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", "/bot")
    output_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    source = os.path.join(bot_dir, "PREDICTED.json")
    destination = os.path.join(output_dir, "PREDICTED.json")

    try:
        with open(source, "rb") as fh:
            data = fh.read()
    except FileNotFoundError:
        return fail(f"source file not found: {source}")
    except OSError as exc:
        return fail(f"cannot read {source}: {exc}")

    problem = validate(data)
    if problem is not None:
        return fail(problem)

    try:
        os.makedirs(output_dir, exist_ok=True)
    except OSError as exc:
        return fail(f"cannot create output directory {output_dir}: {exc}")

    # Atomic write via a staging temp file in the same directory.
    # mkstemp creates files with mode 0600, so chmod the staging
    # file to 0644 before the rename and chmod the final
    # destination again afterwards; the grader rejects 0600 output.
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(
            dir=output_dir, prefix=".PREDICTED.", suffix=".tmp"
        )
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, destination)
        tmp_path = None
        os.chmod(destination, 0o644)
    except OSError as exc:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        return fail(f"cannot write {destination}: {exc}")

    print(f"copied {source} -> {destination} ({len(data)} bytes, mode 0644)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
