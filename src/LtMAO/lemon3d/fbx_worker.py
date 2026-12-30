"""Run Autodesk FBX conversions in a disposable child interpreter.

The bundled Autodesk FBX binding raises a Windows access violation from its
native module finalizers during normal CPython shutdown. Keeping the binding in
a child process prevents that native cleanup from taking down the Qt GUI. The
child flushes all conversion output and terminates with os._exit only after
the conversion has returned and its output files have been closed.
"""

from __future__ import annotations

import os
import subprocess
import sys
import traceback
from pathlib import Path


_ALLOWED_OPERATIONS = {"skin-to-fbx", "fbx-to-skin", "ci-probe"}


def _worker_python() -> str:
    """Prefer python.exe over pythonw.exe so the child can stream its logs."""
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        console_python = executable.with_name("python.exe")
        if console_python.is_file():
            return str(console_python)
    return sys.executable


def run_fbx_worker(operation: str, *arguments: str) -> None:
    """Run an FBX operation outside the GUI process and stream its output."""
    if operation not in _ALLOWED_OPERATIONS:
        raise ValueError(f"Unsupported FBX worker operation: {operation}")

    command = [
        _worker_python(),
        "-m",
        "LtMAO.lemon3d.fbx_worker",
        operation,
        *(str(argument) for argument in arguments),
    ]
    environment = os.environ.copy()
    environment["PYTHONUNBUFFERED"] = "1"
    environment["PYTHONUTF8"] = "1"

    try:
        process = subprocess.Popen(
            command,
            cwd=os.getcwd(),
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as error:
        raise RuntimeError(f"Could not start the FBX worker: {error}") from error

    if process.stdout is not None:
        try:
            for line in process.stdout:
                message = line.rstrip("\r\n")
                if message:
                    print(message)
        finally:
            process.stdout.close()

    return_code = process.wait()
    if return_code != 0:
        raise RuntimeError(
            f"FBX worker failed with exit code {return_code}: {operation}"
        )


def _require_output_file(path: str, label: str) -> None:
    output = Path(path)
    if not output.is_file():
        raise FileNotFoundError(f"FBX conversion did not create {label}: {path}")
    if output.stat().st_size == 0:
        raise RuntimeError(f"FBX conversion created an empty {label}: {path}")


def skin_to_fbx(skl_path: str, skn_path: str, anm_path: str, fbx_path: str) -> None:
    """Convert SKL/SKN/ANM files to FBX in an isolated worker process."""
    run_fbx_worker("skin-to-fbx", skl_path, skn_path, anm_path, fbx_path)
    _require_output_file(fbx_path, "FBX")


def fbx_to_skin(fbx_path: str, skl_path: str, skn_path: str, anm_path: str) -> None:
    """Convert FBX to SKL/SKN/ANM files in an isolated worker process."""
    run_fbx_worker("fbx-to-skin", fbx_path, skl_path, skn_path, anm_path)
    _require_output_file(skl_path, "SKL")
    _require_output_file(skn_path, "SKN")
    if not Path(anm_path).is_dir():
        raise FileNotFoundError(f"FBX conversion did not create the animation folder: {anm_path}")


def _exit_worker(exit_code: int) -> None:
    """Flush logs, then bypass the FBX extension's faulty process finalizers."""
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(exit_code)


def _run_ci_probe(output_path: str) -> None:
    """Exercise the same FBX manager/import/export APIs used by Lemon3D."""
    # Import the complete Lemon3D FBX conversion package here, not in
    # the parent smoke-test process. Autodesk's native finalizers are not safe
    # for normal CPython shutdown on Windows.
    from . import lemon_fbx
    from fbx import (
        FbxExporter,
        FbxImporter,
        FbxIOSettings,
        FbxManager,
        FbxNode,
        FbxScene,
    )

    manager = FbxManager()
    io_settings = FbxIOSettings.Create(manager, "LtMAO_CI_IO")
    manager.SetIOSettings(io_settings)

    scene = FbxScene.Create(manager, "LtMAO_CI_Scene")
    node = FbxNode.Create(scene, "LtMAO_CI_Node")
    scene.GetRootNode().AddChild(node)

    exporter = FbxExporter.Create(manager, "LtMAO_CI_Exporter")
    if not exporter.Initialize(output_path):
        raise RuntimeError("FBX exporter initialization failed")
    if not exporter.Export(scene):
        raise RuntimeError("FBX scene export failed")
    exporter.Destroy()

    importer = FbxImporter.Create(manager, "LtMAO_CI_Importer")
    if not importer.Initialize(output_path):
        raise RuntimeError("FBX importer initialization failed")
    imported_scene = FbxScene.Create(manager, "LtMAO_CI_Imported")
    if not importer.Import(imported_scene):
        raise RuntimeError("FBX scene import failed")
    importer.Destroy()

    child_names = [
        imported_scene.GetRootNode().GetChild(index).GetName()
        for index in range(imported_scene.GetRootNode().GetChildCount())
    ]
    if "LtMAO_CI_Node" not in child_names:
        raise RuntimeError(f"FBX round-trip lost the test node: {child_names}")

    manager.Destroy()
    print("FBX worker: export/import round-trip completed.", flush=True)


def _worker_main() -> None:
    try:
        if len(sys.argv) < 2:
            raise ValueError("Missing FBX worker operation")

        operation, *arguments = sys.argv[1:]
        if operation == "skin-to-fbx":
            if len(arguments) != 4:
                raise ValueError("skin-to-fbx requires SKL, SKN, ANM folder, and FBX paths")
            from . import lemon_fbx

            lemon_fbx.skin_to_fbx(*arguments)
        elif operation == "fbx-to-skin":
            if len(arguments) != 4:
                raise ValueError("fbx-to-skin requires FBX, SKL, SKN, and ANM folder paths")
            from . import lemon_fbx

            lemon_fbx.fbx_to_skin(*arguments)
        elif operation == "ci-probe":
            if len(arguments) != 1:
                raise ValueError("ci-probe requires one temporary FBX output path")
            _run_ci_probe(arguments[0])
        else:
            raise ValueError(f"Unsupported FBX worker operation: {operation}")

        _exit_worker(0)
    except BaseException:
        traceback.print_exc()
        _exit_worker(1)


if __name__ == "__main__":
    _worker_main()
