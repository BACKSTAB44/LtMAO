"""Pack and unpack LeagueToolkit .modpkg files using the bundled native helper."""

import subprocess
from pathlib import Path


def _helper_path():
    helper = Path(__file__).resolve().parent / "native" / "modpkg_helper.exe"
    if not helper.is_file():
        raise FileNotFoundError(
            "The bundled modpkg helper is missing. Re-download the latest LtMAO package."
        )
    return helper


def _run_helper(operation, path):
    executable = _helper_path()
    result = subprocess.run(
        [str(executable), operation, str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )

    stdout = (result.stdout or "").strip()
    stderr = (result.stderr or "").strip()
    if result.returncode != 0:
        details = stderr or stdout
        suffix = f": {details}" if details else ""
        raise RuntimeError(
            f"modpkg {operation} failed with exit code {result.returncode}{suffix}"
        )

    return stdout or stderr or "Operation completed."


def pack_folder(folder_path):
    folder = Path(folder_path)
    if not folder.is_dir():
        raise ValueError(f"Expected a mod project folder: {folder}")
    return _run_helper("pack", folder)


def unpack_modpkg(archive_path):
    archive = Path(archive_path)
    if not archive.is_file() or archive.suffix.lower() != ".modpkg":
        raise ValueError(f"Expected an existing .modpkg file: {archive}")
    return _run_helper("unpack", archive)


def convert_path(path):
    source = Path(path)
    if source.is_dir():
        return pack_folder(source)
    if source.suffix.lower() == ".modpkg":
        return unpack_modpkg(source)
    raise ValueError(f"Expected a mod project folder or .modpkg file: {source}")
