"""Install and remove RitoShark's Windows Explorer .tex thumbnail provider."""

import hashlib
import os
import platform
import subprocess
import sys
import urllib.request
from pathlib import Path


VERSION = "v1.1.0"
DOWNLOAD_URL = (
    "https://github.com/RitoShark/TexThumbnailProvider/releases/download/"
    f"{VERSION}/TexThumbnailProvider.dll"
)
EXPECTED_SHA256 = (
    "6cdfdbbcddacf7881939b454b9e2d32a3dfa305616ce40522e27336c564e84cf"
)
CLSID = "{243B3EEC-8FD0-44CD-95AD-BEAFDCE52CBF}"
REGISTRY_CLSID_KEY = rf"Software\Classes\CLSID\{CLSID}"
INSTALL_SUBDIR = Path("RitoShark") / "TexThumbnailProvider"
DLL_NAME = "TexThumbnailProvider.dll"


def _require_supported_windows():
    if os.name != "nt":
        raise RuntimeError("TEX Explorer thumbnails can only be installed on Windows.")

    architecture = (
        os.environ.get("PROCESSOR_ARCHITEW6432")
        or os.environ.get("PROCESSOR_ARCHITECTURE")
        or platform.machine()
    ).lower()
    if architecture not in {"amd64", "x86_64"}:
        raise RuntimeError(
            "TexThumbnailProvider v1.1.0 requires 64-bit Windows (x64)."
        )


def _install_directory():
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("Could not locate the current user's LOCALAPPDATA folder.")
    return Path(local_app_data) / INSTALL_SUBDIR


def _target_dll():
    return _install_directory() / DLL_NAME


def _regsvr32_path():
    windows_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))

    # A 32-bit Python process on 64-bit Windows must use Sysnative to reach
    # the native x64 regsvr32 rather than the redirected SysWOW64 version.
    if sys.maxsize <= 2**32:
        sysnative = windows_dir / "Sysnative" / "regsvr32.exe"
        if sysnative.is_file():
            return sysnative

    return windows_dir / "System32" / "regsvr32.exe"


def _run_regsvr32(unregister, dll_path):
    regsvr32 = _regsvr32_path()
    if not regsvr32.is_file():
        raise RuntimeError(f"Could not find Windows regsvr32: {regsvr32}")

    arguments = [str(regsvr32), "/s"]
    if unregister:
        arguments.append("/u")
    arguments.append(str(dll_path))

    result = subprocess.run(
        arguments,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        suffix = f": {details}" if details else ""
        operation = "unregister" if unregister else "register"
        raise RuntimeError(
            f"Could not {operation} TexThumbnailProvider.dll "
            f"(regsvr32 exit code {result.returncode}){suffix}"
        )


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_sha256(path, expected=EXPECTED_SHA256):
    actual = _file_sha256(path)
    if actual.lower() != expected.lower():
        raise RuntimeError(
            "The downloaded TexThumbnailProvider.dll failed its SHA-256 "
            f"check (expected {expected}, got {actual})."
        )
    return actual


def is_enabled():
    """Return True only when the pinned DLL is present and registered for this user."""
    if os.name != "nt":
        return False

    try:
        dll_path = _target_dll()
        if not dll_path.is_file() or _file_sha256(dll_path).lower() != EXPECTED_SHA256:
            return False

        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            REGISTRY_CLSID_KEY + r"\InprocServer32",
        ) as key:
            registered_path, _ = winreg.QueryValueEx(key, "")

        return os.path.normcase(os.path.abspath(registered_path)) == os.path.normcase(
            os.path.abspath(dll_path)
        )
    except (OSError, RuntimeError, ValueError):
        return False


def enable():
    """Download the pinned release, verify it, and register it per-user."""
    _require_supported_windows()

    install_dir = _install_directory()
    install_dir.mkdir(parents=True, exist_ok=True)
    dll_path = install_dir / DLL_NAME
    temporary_path = install_dir / (DLL_NAME + ".download")

    request = urllib.request.Request(
        DOWNLOAD_URL,
        headers={"User-Agent": "LtMAO-TexThumbnailProvider"},
    )

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            with open(temporary_path, "wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)

        _verify_sha256(temporary_path)

        # Remove the previous registration before replacing an older DLL.
        if dll_path.is_file():
            try:
                _run_regsvr32(True, dll_path)
            except RuntimeError:
                # If a previous DLL is damaged or no longer loadable, remove only
                # this provider's per-user registrations before replacing it.
                _remove_registry_entries_without_dll()

        os.replace(temporary_path, dll_path)
        _run_regsvr32(False, dll_path)

        if not is_enabled():
            raise RuntimeError(
                "The DLL was registered, but Windows did not report the "
                "expected v1.1.0 handler registration."
            )

        return (
            f"TexThumbnailProvider {VERSION} is enabled for the current Windows "
            "user. No administrator rights were required. Cached thumbnails "
            "may need a refresh before existing .tex files repaint."
        )
    finally:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass


def _delete_registry_tree(root, subkey):
    """Best-effort removal of a provider CLSID key left behind without its DLL."""
    try:
        import winreg

        with winreg.OpenKey(
            root,
            subkey,
            0,
            winreg.KEY_READ | winreg.KEY_WRITE,
        ) as key:
            while True:
                try:
                    child = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_registry_tree(key, child)
        winreg.DeleteKey(root, subkey)
    except OSError:
        pass


def _remove_registry_entries_without_dll():
    """Remove only the HKCU handler keys owned by this provider."""
    import winreg

    shell_extension = r"ShellEx\{e357fccd-a995-4576-b01f-234630154e96}"
    classes_key = r"Software\Classes"

    # CLSID belongs exclusively to TexThumbnailProvider.
    _delete_registry_tree(winreg.HKEY_CURRENT_USER, REGISTRY_CLSID_KEY)

    def delete_ours(key_path):
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                key_path,
                0,
                winreg.KEY_READ,
            ) as key:
                value, _ = winreg.QueryValueEx(key, "")
            if str(value).strip("{}").lower() == CLSID.strip("{}").lower():
                _delete_registry_tree(winreg.HKEY_CURRENT_USER, key_path)
        except OSError:
            pass

    delete_ours(classes_key + "\\.tex\\" + shell_extension)
    delete_ours(classes_key + "\\SystemFileAssociations\\.tex\\" + shell_extension)

    # The upstream DLL also installs under the .tex ProgID to override
    # other thumbnail handlers. Resolve it the same way the DLL does:
    # per-user registration first, then machine registration.
    prog_id = None
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, classes_key + "\\.tex") as key:
                prog_id, _ = winreg.QueryValueEx(key, "")
            if prog_id:
                break
        except OSError:
            continue

    if prog_id and str(prog_id).strip("{}").lower() != CLSID.strip("{}").lower():
        delete_ours(classes_key + "\\" + str(prog_id) + "\\" + shell_extension)


def disable():
    """Unregister the provider and remove its per-user DLL."""
    _require_supported_windows()

    dll_path = _target_dll()
    if dll_path.is_file():
        # Use the provider's COM uninstaller first. Fall back to its known
        # per-user keys if the DLL is present but cannot be loaded.
        try:
            _run_regsvr32(True, dll_path)
        except RuntimeError:
            _remove_registry_entries_without_dll()
        dll_path.unlink()
    else:
        _remove_registry_entries_without_dll()

    try:
        dll_path.parent.rmdir()
    except OSError:
        pass

    if is_enabled():
        raise RuntimeError("TexThumbnailProvider is still registered after disabling.")

    return "TexThumbnailProvider has been disabled and its installed DLL removed."
