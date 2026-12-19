"""Non-destructive integration for RitoShark's SCO-to-SCB converter."""

import filecmp
import hashlib
import os
import shutil
import subprocess
import tempfile
import urllib.request
import uuid
from pathlib import Path


VERSION = "v1.0.2"
DOWNLOAD_URL = (
    "https://github.com/RitoShark/Sco-to-Scb-converter/releases/download/"
    f"{VERSION}/sco_fixer.exe"
)
EXPECTED_SHA256 = (
    "fcc4a972f3a298076d1abd76cf7375d4d3ede4a61c7c98d0696d62e4454fbf9c"
)
EXECUTABLE_NAME = "sco_fixer.exe"


def _install_directory():
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("Could not locate the current user's LOCALAPPDATA folder.")
    return Path(local_app_data) / "LtMAO" / "tools" / "Sco-to-Scb-converter" / VERSION


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_executable():
    """Download the pinned upstream release once and verify it before use."""
    install_dir = _install_directory()
    executable = install_dir / EXECUTABLE_NAME

    if executable.is_file():
        try:
            if _sha256(executable).lower() == EXPECTED_SHA256:
                return executable
        except OSError:
            pass

        # Never replace a potentially in-use or damaged executable in place.
        install_dir = install_dir.parent / f"{VERSION}-{uuid.uuid4().hex[:8]}"
        executable = install_dir / EXECUTABLE_NAME

    install_dir.mkdir(parents=True, exist_ok=True)
    temporary_path = install_dir / f".{EXECUTABLE_NAME}.{uuid.uuid4().hex}.download"
    request = urllib.request.Request(
        DOWNLOAD_URL,
        headers={"User-Agent": "LtMAO-ScoToScb"},
    )

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            with open(temporary_path, "wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)

        actual = _sha256(temporary_path)
        if actual.lower() != EXPECTED_SHA256:
            raise RuntimeError(
                "The downloaded SCO-to-SCB converter failed its SHA-256 check "
                f"(expected {EXPECTED_SHA256}, got {actual})."
            )

        os.replace(temporary_path, executable)
        return executable
    finally:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass


def _run_converter(executable, target):
    """Run the upstream CLI and satisfy its final Press Enter prompt."""
    result = subprocess.run(
        [str(executable), str(target)],
        input="\n",
        capture_output=True,
        text=True,
        errors="replace",
        timeout=600,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )

    output = (result.stdout or "").strip()
    if output:
        for line in output.splitlines():
            print(line)
    errors = (result.stderr or "").strip()
    if errors:
        for line in errors.splitlines():
            print(line)

    if result.returncode != 0:
        details = errors or output
        suffix = f": {details}" if details else ""
        raise RuntimeError(
            f"The SCO-to-SCB converter exited with code {result.returncode}{suffix}"
        )


def _copy_atomic(source, destination):
    """Copy a generated file without leaving a partially written destination."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    os.close(fd)
    temporary_path = Path(temporary_name)
    try:
        shutil.copy2(source, temporary_path)
        os.replace(temporary_path, destination)
    finally:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass


def convert_sco_file(sco_path):
    """Create a sibling SCB while preserving the selected original SCO."""
    source = Path(sco_path)
    if not source.is_file() or source.suffix.lower() != ".sco":
        raise ValueError(f"Expected an existing .sco file: {source}")

    executable = _ensure_executable()
    with tempfile.TemporaryDirectory(prefix="LtMAO-sco2scb-") as temporary_dir:
        staged_sco = Path(temporary_dir) / source.name
        shutil.copy2(source, staged_sco)
        _run_converter(executable, staged_sco)

        staged_scb = staged_sco.with_suffix(".scb")
        if not staged_scb.is_file():
            raise RuntimeError(
                f"The converter did not create the expected output: {staged_scb.name}"
            )

        destination = source.with_suffix(".scb")
        _copy_atomic(staged_scb, destination)

    return f"Created {destination}; original SCO was preserved."


def _stage_raw_directory(source, staging):
    """Copy only SCO and BIN inputs while retaining their directory structure."""
    sco_count = 0
    for root, dirs, files in os.walk(source):
        relative_root = Path(root).relative_to(source)
        for filename in files:
            suffix = Path(filename).suffix.lower()
            if suffix not in {".sco", ".bin"}:
                continue

            source_file = Path(root) / filename
            staged_file = staging / relative_root / filename
            staged_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, staged_file)
            if suffix == ".sco":
                sco_count += 1

    return sco_count


def convert_directory(folder_path):
    """Convert all SCOs in a folder, keep originals, and update BIN references."""
    source = Path(folder_path)
    if not source.is_dir():
        raise ValueError(f"Expected an existing directory: {source}")

    with tempfile.TemporaryDirectory(prefix="LtMAO-sco2scb-") as temporary_dir:
        staging = Path(temporary_dir) / "input"
        staging.mkdir()
        sco_count = _stage_raw_directory(source, staging)
        if not sco_count:
            return f"No .sco files found in {source}."

        executable = _ensure_executable()
        _run_converter(executable, staging)

        converted_count = 0
        updated_bin_count = 0

        for root, dirs, files in os.walk(staging):
            relative_root = Path(root).relative_to(staging)
            for filename in files:
                staged_file = Path(root) / filename
                suffix = staged_file.suffix.lower()
                if suffix not in {".scb", ".bin"}:
                    continue

                destination = source / relative_root / filename
                if suffix == ".bin" and destination.is_file():
                    try:
                        if filecmp.cmp(staged_file, destination, shallow=False):
                            continue
                    except OSError:
                        pass

                _copy_atomic(staged_file, destination)
                if suffix == ".scb":
                    converted_count += 1
                else:
                    updated_bin_count += 1

    return (
        f"Created {converted_count} .scb file(s), updated "
        f"{updated_bin_count} .bin file(s); original .sco files were preserved."
    )


def convert_path(path):
    """Accept a directory, SCO file, or SCB with a matching sibling SCO."""
    source = Path(path)
    if source.is_dir():
        return convert_directory(source)

    suffix = source.suffix.lower()
    if suffix == ".sco":
        return convert_sco_file(source)

    if suffix == ".scb":
        paired_sco = source.with_suffix(".sco")
        if paired_sco.is_file():
            return convert_sco_file(paired_sco)
        raise FileNotFoundError(
            f"No matching source SCO was found beside {source.name}: {paired_sco.name}"
        )

    raise ValueError(f"Expected a directory, .sco, or .scb file: {source}")
