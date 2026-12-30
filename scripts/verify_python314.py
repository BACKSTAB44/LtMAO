from __future__ import annotations

import argparse
import ctypes
import ast
import compileall
import importlib
import os
import gzip
import subprocess
import sys
import tempfile
import warnings
from io import BytesIO
from pathlib import Path


def fail(message: str) -> None:
    raise SystemExit(f"FAIL: {message}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    os.chdir(root)

    if sys.version_info[:2] != (3, 14):
        fail(f"Expected CPython 3.14, got {sys.version}")

    import sysconfig
    if sysconfig.get_config_var("Py_GIL_DISABLED") in (1, True, "1"):
        fail("The migration must use the standard GIL-enabled CPython build.")
    if hasattr(sys, "_jit") and sys._jit.is_enabled():
        fail("The experimental Python JIT must remain disabled for this migration.")
    print("OK standard GIL-enabled CPython build; experimental JIT disabled")

    removed_stdlib = {
        "aifc", "asynchat", "asyncore", "cgi", "cgitb", "chunk",
        "crypt", "imghdr", "mailcap", "msilib", "nis", "nntplib",
        "ossaudiodev", "pipes", "sndhdr", "spwd", "sunau", "telnetlib",
        "uu", "xdrlib", "imp", "distutils", "smtpd", "lib2to3",
    }
    annotation_introspection = []
    for source in (root / "src").rglob("*.py"):
        try:
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        except (OSError, SyntaxError, UnicodeDecodeError) as error:
            fail(f"Could not parse {source}: {error}")
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = [alias.name.split(".", 1)[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported = [node.module.split(".", 1)[0]]
            else:
                imported = []
            if any(name in removed_stdlib for name in imported):
                fail(f"Removed standard-library import in {source}:{getattr(node, 'lineno', '?')}: {imported}")
            if isinstance(node, ast.Attribute) and node.attr in {
                "__annotations__", "get_type_hints", "get_annotations"
            }:
                annotation_introspection.append(f"{source}:{node.lineno}:{node.attr}")
            if isinstance(node, ast.Name) and node.id in {"get_type_hints", "get_annotations"}:
                annotation_introspection.append(f"{source}:{node.lineno}:{node.id}")
    if annotation_introspection:
        fail(
            "Review annotation introspection for Python 3.14's deferred annotation "
            "semantics: " + ", ".join(annotation_introspection)
        )
    print("OK source audit: no removed stdlib imports or eager annotation introspection")

    runtime_dir = Path(sys.executable).resolve().parent
    required_runtime_files = (
        "python314.dll",
        "python3.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
    )
    missing_runtime_files = [
        name for name in required_runtime_files
        if not (runtime_dir / name).is_file()
    ]
    if missing_runtime_files:
        fail(
            "The embeddable runtime is missing required launcher/runtime DLLs: "
            + ", ".join(missing_runtime_files)
        )
    print("OK Python DLLs and bundled MSVC runtime files are present")

    python_dll = ctypes.WinDLL(str(runtime_dir / "python314.dll"))
    try:
        getattr(python_dll, "Py_Main")
    except AttributeError:
        fail("python314.dll does not export Py_Main for the native LtMAO.exe launcher.")
    print("OK python314.dll exports Py_Main for the native LtMAO.exe launcher")

    forbidden = ("python313", "cp311", "cp313", "pythoncom313", "pywintypes313")
    stale = [
        p for p in runtime_dir.rglob("*")
        if p.is_file()
        and any(tag in p.name.lower() for tag in forbidden)
    ]
    if stale:
        fail("Non-3.14 ABI artifacts remain in cpy: " + ", ".join(map(str, stale)))

    # Blender embeds its own Python and needs its own FBX ABI adapters. These
    # live outside cpy, keeping the actual LtMAO runtime strictly CPython 3.14.
    host_bindings = {
        "Blender 5.0 (CPython 3.11)": root / "res/tools/lemon3d/fbx_bindings/blender-5.0/fbx.cp311-win_amd64.pyd",
        "Blender 5.1+ (CPython 3.13)": root / "res/tools/lemon3d/fbx_bindings/blender-5.1/fbx.cp313-win_amd64.pyd",
    }
    missing_host_bindings = [label for label, path in host_bindings.items() if not path.is_file()]
    if missing_host_bindings:
        fail("Blender host FBX bindings are missing: " + ", ".join(missing_host_bindings))
    print("OK cpy contains only CPython 3.14 extensions; Blender host ABI adapters are isolated under res/tools")

    warnings.simplefilter("error", SyntaxWarning)
    if not compileall.compile_dir(str(root / "src"), quiet=1, force=True):
        fail("compileall found a source compilation error.")

    # Import every application-side module, not only a hand-picked set of tools.
    # Maya's plug-in entry points must execute inside Autodesk Maya's own Python
    # runtime, so compile them above but do not import them in the bundled GUI.
    package_root = root / "src" / "LtMAO"
    skipped_host_modules = []
    imported_modules = []
    for source in sorted(package_root.rglob("*.py")):
        relative = source.relative_to(root / "src")
        parts = list(relative.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        # Autodesk's FBX extension can raise an access violation from
        # native module finalizers on normal interpreter shutdown. Its package
        # is imported and exercised in the disposable FBX worker below.
        if "lemon_fbx" in parts:
            skipped_host_modules.append(str(relative))
            continue
        if "lemon_maya" in parts and "plugins" in parts:
            skipped_host_modules.append(str(relative))
            continue
        module_name = ".".join(parts)
        if not module_name:
            continue
        importlib.import_module(module_name)
        imported_modules.append(module_name)
    print(
        f"OK imported {len(imported_modules)} LtMAO application modules; "
        f"left {len(skipped_host_modules)} host-specific modules to their "
        "matching Blender/Maya Python environments or isolated FBX worker"
    )

    cli = subprocess.run(
        [sys.executable, str(root / "src" / "cli.py"), "--help"],
        cwd=root,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=30,
    )
    if cli.returncode != 0 or "LtMAO-nxt command line interface" not in cli.stdout:
        fail("CLI --help failed under Python 3.14:\n" + cli.stdout + "\n" + cli.stderr)
    print("OK CLI argument parser / help command")

    modules = (
        "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets", "PySide6.QtSvg",
        "PIL.Image", "pyaudio", "audioop", "pyzstd", "xxhash",
        # The portable runtime does not execute .pth hooks automatically;
        # winLT imports this bootstrap explicitly before its COM operations.
        "pywin32_bootstrap", "win32api", "pythoncom", "win32com.client",
        "requests",
        "natsort", "userpaths",
        "LtMAO.setting", "LtMAO.hash_helper", "LtMAO.pyRitoFile.wad",
        "LtMAO.wad_tool", "LtMAO.bnk_tool",
        "LtMAO.lemon3d.fbx_worker", "LtMAO.troygrade",
        "LtMAO.qtGUI.control",
    )
    for name in modules:
        importlib.import_module(name)
        print(f"OK import {name}")

    # hash_helper uses a tiny event-backed future to avoid importing the much
    # larger concurrent.futures package on the first GUI startup path.
    # Validate the operations used by its parallel download coordinator.
    import threading
    from LtMAO.hash_helper import _SyncFuture
    ready = _SyncFuture()
    try:
        ready.result(timeout=0)
    except TimeoutError:
        pass
    else:
        fail("Hash download future did not time out while still pending.")
    ready.set_result("hash-result")
    if ready.result(timeout=0) != "hash-result" or ready.exception(timeout=0) is not None:
        fail("Hash download future result handling failed.")

    expected_error = ValueError("hash download failure")
    failed = _SyncFuture()
    failed.set_exception(expected_error)
    if failed.exception(timeout=0) is not expected_error:
        fail("Hash download future did not preserve its worker exception.")
    try:
        failed.result(timeout=0)
    except ValueError as actual_error:
        if actual_error is not expected_error:
            fail("Hash download future replaced the original worker exception.")
    else:
        fail("Hash download future did not re-raise its worker exception.")

    threaded = _SyncFuture()
    worker = threading.Thread(target=lambda: threaded.set_result(314))
    worker.start()
    worker.join(timeout=5)
    if worker.is_alive() or threaded.result(timeout=0) != 314:
        fail("Hash download future did not wake a waiting thread.")
    print("OK hash-helper event-backed future result, exception, timeout and thread signaling")

    from PIL import Image
    image = Image.new("RGBA", (8, 8), (40, 100, 180, 255))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    with Image.open(buffer) as reopened:
        if reopened.size != (8, 8) or reopened.getpixel((0, 0)) != (40, 100, 180, 255):
            fail("Pillow PNG round-trip failed.")
    print("OK Pillow PNG round-trip")

    import audioop
    audio = bytes.fromhex("0100020003000400")
    if len(audioop.mul(audio, 2, 0.5)) != len(audio):
        fail("audioop-lts PCM sample operation failed.")
    print("OK audioop-lts PCM operation")

    import pyzstd
    payload = (b"LtMAO Python 3.14 Zstandard validation\x00" * 1024)
    compressed = pyzstd.compress(payload)
    if pyzstd.decompress(compressed) != payload:
        fail("pyzstd Zstandard round-trip failed.")
    print("OK pyzstd Zstandard round-trip")

    from LtMAO.pyRitoFile.wad import WADChunk, WADCompressionType
    streaming_chunk = WADChunk.default(
        compressed_size=len(compressed),
        decompressed_size=len(payload),
        compression_type=WADCompressionType.Zstd,
    )
    prefix = streaming_chunk.read_prefix(BytesIO(compressed), size=137)
    if prefix != payload[:137]:
        fail("WAD streaming Zstandard prefix decompression failed.")
    print("OK WAD streaming Zstandard prefix decompression")

    from LtMAO import wad_tool
    with tempfile.TemporaryDirectory(prefix="ltmao_wad314_") as temporary:
        temporary_path = Path(temporary)
        source_dir = temporary_path / "source"
        extracted_dir = temporary_path / "extracted"
        source_dir.mkdir()
        wad_path = temporary_path / "python314_smoke.wad.client"
        file_payload = (b"LtMAO WAD Python 3.14 round-trip\x00" * 4096)
        (source_dir / "sample.txt").write_bytes(file_payload)
        wad_tool.pack(str(source_dir), str(wad_path))
        from LtMAO.pyRitoFile.wad import WADHasher
        sample_hash = WADHasher.hash_to_hex(
            WADHasher.raw_or_hex_to_hash("sample.txt")
        )
        hashtables = {"hashes.game.txt": {sample_hash: "sample.txt"}}
        wad_tool.unpack(str(wad_path), str(extracted_dir), hashtables)
        actual = (extracted_dir / "sample.txt").read_bytes()
        if actual != file_payload:
            fail("WAD pack/unpack functional round-trip failed.")
    print("OK LtMAO WAD pack/unpack functional round-trip")

    import xxhash
    if not xxhash.xxh64(payload).hexdigest():
        fail("xxhash did not return a digest.")
    print("OK xxhash digest")

    import pyaudio
    if not hasattr(pyaudio, "PyAudio") or not hasattr(pyaudio, "paContinue"):
        fail("PyAudio API is incomplete.")
    portaudio_version = pyaudio.get_portaudio_version_text()
    if not portaudio_version:
        fail("PortAudio did not return its version string.")
    print(f"OK PyAudio / PortAudio native API ({portaudio_version})")

    import win32api
    if not isinstance(win32api.GetVersion(), int):
        fail("pywin32 GetVersion returned an unexpected value.")
    import userpaths
    desktop_path = userpaths.get_desktop()
    if not desktop_path or not os.path.isdir(desktop_path):
        fail(f"userpaths could not resolve the current user's Desktop folder: {desktop_path!r}")
    print(f"OK userpaths Desktop-folder lookup ({desktop_path})")
    import pythoncom
    from win32com.client import Dispatch
    with tempfile.TemporaryDirectory(prefix="ltmao_com314_") as temporary:
        shortcut_path = Path(temporary) / "python314-smoke.lnk"
        pythoncom.CoInitialize()
        shell = None
        shortcut = None
        try:
            shell = Dispatch("WScript.Shell")
            shortcut = shell.CreateShortCut(str(shortcut_path))
            shortcut.Targetpath = sys.executable
            shortcut.WorkingDirectory = str(root)
            shortcut.Description = "LtMAO Python 3.14 COM smoke test"
            shortcut.save()
        finally:
            # Release the IUnknown proxies before uninitializing this thread.
            shortcut = None
            shell = None
            pythoncom.CoUninitialize()
        if not shortcut_path.is_file() or shortcut_path.stat().st_size == 0:
            fail("WScript.Shell COM shortcut round-trip failed.")
    print("OK pywin32 / COM initialization and WScript.Shell shortcut creation")

    from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QVBoxLayout, QWidget
    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    central = QWidget()
    layout = QVBoxLayout(central)
    layout.addWidget(QLabel("LtMAO Python 3.14 Qt smoke test"))
    window.setCentralWidget(central)
    window.resize(640, 360)
    window.show()
    app.processEvents()
    pixmap = window.grab()
    if pixmap.isNull() or pixmap.size().width() <= 0:
        fail("Qt could not render a window.")
    window.close()

    import PySide6
    site_packages = Path(sys.executable).resolve().parent / "Lib" / "site-packages"
    if list(site_packages.glob("PySide6_Addons*.dist-info")):
        fail("The lean runtime unexpectedly contains the unused PySide6 Addons package.")
    if getattr(PySide6, "__version__", None) != "6.10.3":
        fail(f"Expected PySide6 6.10.3, got {getattr(PySide6, '__version__', None)!r}.")

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer
    checkbox_svg = root / "res" / "ui" / "checkbox-checked.svg"
    renderer = QSvgRenderer(str(checkbox_svg))
    if not renderer.isValid():
        fail("QtSvg could not parse the LtMAO checkbox indicator SVG.")
    svg_pixmap = QPixmap(24, 24)
    svg_pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(svg_pixmap)
    renderer.render(painter)
    painter.end()
    if svg_pixmap.isNull() or svg_pixmap.toImage().isNull():
        fail("QtSvg could not render the LtMAO checkbox indicator.")
    svg_icon = QIcon(str(checkbox_svg))
    if svg_icon.isNull() or svg_icon.pixmap(24, 24).isNull():
        fail("Qt's SVG icon/image plugin could not load the LtMAO checkbox indicator.")
    print("OK PySide6 / Qt offscreen render and SVG checkbox indicator")

    with tempfile.TemporaryDirectory(prefix="ltmao_fbx314_") as temporary:
        output = Path(temporary) / "python314_roundtrip.fbx"
        run = subprocess.run(
            [sys.executable, "-m", "LtMAO.lemon3d.fbx_worker", "ci-probe", str(output)],
            cwd=root, text=True, encoding="utf-8", errors="replace",
            capture_output=True, timeout=90,
        )
        if run.returncode != 0:
            fail("Autodesk FBX round-trip failed:\n" + run.stdout + "\n" + run.stderr)
        if not output.is_file() or output.stat().st_size == 0:
            fail("Autodesk FBX round-trip produced no FBX file.")
    print("OK Autodesk FBX import/export round-trip")

    print(f"PASS: CPython {sys.version.split()[0]} runtime smoke checks completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
