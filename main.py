#!/usr/bin/env python3
"""Deterministic sandbox entrypoint for meridian-calm-momentum.

Copies PREDICTED.json from the program folder to /output/PREDICTED.json.
No network, no randomness, no deletion of the output directory.
Exits 0 on success.
"""

import os
import shutil
import sys


def find_source():
    candidates = [
        "/bot/PREDICTED.json",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "PREDICTED.json"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def main():
    src = find_source()
    if src is None:
        print("PREDICTED.json not found next to program", file=sys.stderr)
        return 1
    os.makedirs("/output", exist_ok=True)
    dst = os.path.join("/output", "PREDICTED.json")
    if os.path.abspath(src) != os.path.abspath(dst):
        shutil.copyfile(src, dst)
    print(f"copied {src} -> {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
