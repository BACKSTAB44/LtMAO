#!/usr/bin/env python3
"""Test a separately built Autodesk FBX binding against the bundled runtime.

The current bundled extension is known to crash during CPython shutdown. This
probe downloads a pinned CPython 3.13 wheel, verifies its SHA-256, and tests it
from an isolated path without modifying the bundled extension.
"""

from __future__ import annotations

import hashlib
import io
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

WHEEL_URL = (
    "https://github.com/nielsvaes/fbx-python-bindings/releases/download/"
    "2020.3.4/fbx-2020.3.4-cp313-none-win_amd64.whl"
)
WHEEL_SHA256 = "f1e8a6a7da508adbebe46f30cbf6c72aa994ce1e861045d836fbf10f05c0df10"
PYD_NAME = "fbx.cp313-win_amd64.pyd"

IMPORT_SOURCE = r"""
import sys
sys.path.insert(0, sys.argv[1])
import fbx
from fbx import (
    FbxManager, FbxImporter, FbxExporter, FbxIOSettings, FbxScene, FbxNode,
    FbxSkeleton, FbxMesh, FbxCriteria, FbxAnimStack, FbxAnimLayer,
    FbxAnimCurveDef, FbxTime, FbxTimeSpan, FbxGlobalSettings, FbxNull,
    FbxVector4, FbxQuaternion, FbxAMatrix, FbxSkin, FbxCluster,
    FbxLayerElement, FbxSurfaceLambert, FbxVector4Array, FbxDouble3,
    FbxVector2,
)
print("Alternative FBX binding and LtMAO API imports: PASS", flush=True)
"""

MANAGER_SOURCE = r"""
import sys
sys.path.insert(0, sys.argv[1])
import fbx
manager = fbx.FbxManager()
scene = fbx.FbxScene.Create(manager, "LtMAO_CI_Manager_Test")
assert scene is not None
manager.Destroy()
print("Alternative FBX manager lifecycle: PASS", flush=True)
"""

ROUNDTRIP_SOURCE = r"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import fbx

manager = fbx.FbxManager()
scene = fbx.FbxScene.Create(manager, "LtMAO_CI_RoundTrip")
node = fbx.FbxNode.Create(scene, "LtMAO_CI_Node")
scene.GetRootNode().AddChild(node)

with tempfile.TemporaryDirectory() as directory:
    path = str(Path(directory) / "fbx-binding-roundtrip.fbx")

    exporter = fbx.FbxExporter.Create(manager, "LtMAO_CI_Exporter")
    if not exporter.Initialize(path):
        raise RuntimeError("FBX exporter initialization failed")
    if not exporter.Export(scene):
        raise RuntimeError("FBX scene export failed")
    exporter.Destroy()

    importer = fbx.FbxImporter.Create(manager, "LtMAO_CI_Importer")
    if not importer.Initialize(path):
        raise RuntimeError("FBX importer initialization failed")
    imported_scene = fbx.FbxScene.Create(manager, "LtMAO_CI_Imported")
    if not importer.Import(imported_scene):
        raise RuntimeError("FBX scene import failed")
    importer.Destroy()

    names = [
        imported_scene.GetRootNode().GetChild(i).GetName()
        for i in range(imported_scene.GetRootNode().GetChildCount())
    ]
    if "LtMAO_CI_Node" not in names:
        raise RuntimeError(f"Round-trip node missing: {names}")

manager.Destroy()
print("Alternative FBX export/import round-trip: PASS", flush=True)
"""


def run_case(python: str, directory: Path, label: str, source: str) -> None:
    result = subprocess.run(
        [python, "-c", source, str(directory)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=90,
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
    if result.returncode:
        raise RuntimeError(
            f"{label} failed with process exit code {result.returncode}"
        )


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: ci_probe_fbx_candidate.py <bundled-python.exe>")

    python = str(Path(sys.argv[1]).resolve())
    print(f"Bundled interpreter: {python}")
    print("Downloading pinned Autodesk FBX 2020.3.4 CPython 3.13 wheel...")

    request = urllib.request.Request(
        WHEEL_URL,
        headers={"User-Agent": "LtMAO-full-branch-ci"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        wheel_bytes = response.read()

    digest = hashlib.sha256(wheel_bytes).hexdigest()
    if digest != WHEEL_SHA256:
        raise RuntimeError(
            f"FBX wheel SHA-256 mismatch: expected {WHEEL_SHA256}, got {digest}"
        )
    print(f"Wheel SHA-256 verified: {digest}")

    with tempfile.TemporaryDirectory(prefix="ltmao-fbx-candidate-") as temp:
        directory = Path(temp)
        with zipfile.ZipFile(io.BytesIO(wheel_bytes)) as archive:
            candidates = [
                name for name in archive.namelist()
                if Path(name).name == PYD_NAME
            ]
            if len(candidates) != 1:
                raise RuntimeError(
                    f"Expected one {PYD_NAME} in wheel, found {candidates}"
                )
            destination = directory / PYD_NAME
            destination.write_bytes(archive.read(candidates[0]))

        print(
            f"Extracted alternative FBX binding: {destination.stat().st_size:,} bytes"
        )

        run_case(python, directory, "API compatibility", IMPORT_SOURCE)
        run_case(python, directory, "manager lifecycle", MANAGER_SOURCE)
        run_case(python, directory, "export/import round-trip", ROUNDTRIP_SOURCE)

    print("\nPASS: alternative FBX binding passed all compatibility and shutdown checks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
