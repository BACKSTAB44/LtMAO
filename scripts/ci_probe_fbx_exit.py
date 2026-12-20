"""Diagnose the bundled Autodesk FBX extension's interpreter exit behavior."""

from __future__ import annotations

import subprocess
import sys


CASES = (
    (
        "control without FBX",
        "print('control process reached normal shutdown')",
    ),
    (
        "FBX import only",
        "import fbx; print('fbx import completed')",
    ),
    (
        "FBX import and normal sys.exit(0)",
        "import fbx; import sys; print('fbx import completed'); sys.exit(0)",
    ),
    (
        "FBX default manager create/destroy",
        "import fbx; manager = fbx.FbxManager(); manager.Destroy(); "
        "print('default manager lifecycle completed')",
    ),
    (
        "FBX factory manager create/destroy",
        "import fbx; manager = fbx.FbxManager.Create(); manager.Destroy(); "
        "print('factory manager lifecycle completed')",
    ),
    (
        "FBX import with native interpreter shutdown skipped",
        "import fbx; import os; "
        "print('fbx import completed; bypassing native shutdown', flush=True); "
        "os._exit(0)",
    ),
)


def main() -> int:
    print(f"FBX exit diagnostic parent: {sys.executable}")
    print(f"Python version: {sys.version}")
    for label, source in CASES:
        result = subprocess.run(
            [sys.executable, "-c", source],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        print(f"\nCASE: {label}")
        print(f"EXIT CODE: {result.returncode}")
        if result.stdout:
            print("STDOUT:")
            print(result.stdout.rstrip())
        if result.stderr:
            print("STDERR:")
            print(result.stderr.rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
