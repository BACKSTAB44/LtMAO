#!/usr/bin/env python3
"""Verify that FBX work stays in a disposable process and leaves usable output."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from LtMAO.lemon3d.fbx_worker import run_fbx_worker


def main() -> int:
    if "fbx" in sys.modules:
        raise RuntimeError("The GUI-side worker wrapper imported the native FBX module")

    with tempfile.TemporaryDirectory(prefix="ltmao-fbx-worker-") as directory:
        output_path = Path(directory) / "worker-roundtrip.fbx"
        run_fbx_worker("ci-probe", str(output_path))

        if not output_path.is_file():
            raise FileNotFoundError("The isolated FBX worker did not create its FBX file")
        if output_path.stat().st_size == 0:
            raise RuntimeError("The isolated FBX worker created an empty FBX file")

    if "fbx" in sys.modules:
        raise RuntimeError("The parent interpreter unexpectedly loaded the FBX module")

    print("PASS: the FBX round-trip succeeded in a child process.")
    print("PASS: the parent interpreter never loaded the native FBX module.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
