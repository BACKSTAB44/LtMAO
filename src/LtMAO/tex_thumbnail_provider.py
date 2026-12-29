"""Install and remove RitoShark's Windows Explorer .tex thumbnail provider."""

import hashlib
import os
import platform
import subprocess
import sys
import uuid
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
    # Keep each release in its own directory. Explorer/DllHost may keep an older
    # DLL loaded for a long time, so never overwrite a DLL that may be in use.
    return _install_directory() / VERSION / DLL_NAME


def _legacy_target_dll():
    # Previous LtMAO builds installed directly in INSTALL_SUBDIR.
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


def _registered_dll_path():
    if os.name != "nt":
        return None

    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            REGISTRY_CLSID_KEY + r"\InprocServer32",
        ) as key:
            registered_path, _ = winreg.QueryValueEx(key, "")
        return Path(str(registered_path).strip('"'))
    except (OSError, ValueError):
        return None


def _is_inside_install_directory(path):
    try:
        root = os.path.normcase(os.path.abspath(_install_directory()))
        candidate = os.path.normcase(os.path.abspath(path))
        return os.path.commonpath((root, candidate)) == root
    except (OSError, ValueError):
        return False


def _same_path(first, second):
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(
        os.path.abspath(second)
    )


def _notify_shell_association_changed():
    """Tell Explorer to invalidate its thumbnail cache and reload handlers."""
    if os.name != "nt":
        return False

    try:
        import ctypes

        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        notify = shell32.SHChangeNotify
        notify.argtypes = [
            ctypes.c_long,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        notify.restype = None

        # SHCNE_ASSOCCHANGED invalidates the icon/thumbnail cache and refreshes
        # registered shell handlers. FLUSH makes the notification synchronous.
        notify(0x08000000, 0x0000 | 0x1000, None, None)
        return True
    except (AttributeError, OSError):
        return False


def is_enabled():
    """Return True only when our verified DLL is registered for this user."""
    if os.name != "nt":
        return False

    try:
        registered_path = _registered_dll_path()
        if (
            registered_path is None
            or not _is_inside_install_directory(registered_path)
            or not registered_path.is_file()
        ):
            return False
        return _file_sha256(registered_path).lower() == EXPECTED_SHA256
    except (OSError, RuntimeError, ValueError):
        return False


def enable():
    """Download the pinned release, verify it, and register it per-user."""
    _require_supported_windows()

    # Avoid downloading or replacing anything when the correct provider is
    # already enabled. This also makes repeated clicks safe.
    if is_enabled():
        return f"TexThumbnailProvider {VERSION} is already enabled."

    install_dir = _install_directory()
    install_dir.mkdir(parents=True, exist_ok=True)
    temporary_path = install_dir / (
        f".{DLL_NAME}.{uuid.uuid4().hex}.download"
    )

    import urllib.request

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

        # Prefer the clean version-specific path. If a damaged copy already
        # exists there, use a fresh unique directory instead of overwriting it.
        version_directory = install_dir / VERSION
        version_directory.mkdir(parents=True, exist_ok=True)
        dll_path = version_directory / DLL_NAME

        if dll_path.is_file():
            try:
                existing_is_valid = _file_sha256(dll_path).lower() == EXPECTED_SHA256
            except OSError:
                existing_is_valid = False

            if existing_is_valid:
                temporary_path.unlink()
            else:
                version_directory = install_dir / (
                    f"{VERSION}-{uuid.uuid4().hex[:8]}"
                )
                version_directory.mkdir(parents=True, exist_ok=False)
                dll_path = version_directory / DLL_NAME
                os.replace(temporary_path, dll_path)
        else:
            # Destination does not exist, so this never replaces a DLL that
            # Explorer may have loaded from an earlier installation.
            os.replace(temporary_path, dll_path)

        previous_path = _registered_dll_path()
        if previous_path is not None and not _same_path(previous_path, dll_path):
            if _is_inside_install_directory(previous_path) and previous_path.is_file():
                try:
                    _run_regsvr32(True, previous_path)
                except RuntimeError:
                    _remove_registry_entries_without_dll()
            else:
                _remove_registry_entries_without_dll()
        else:
            # Clean up the fixed-path registration used by older LtMAO builds.
            legacy_path = _legacy_target_dll()
            if legacy_path.is_file() and not _same_path(legacy_path, dll_path):
                try:
                    _run_regsvr32(True, legacy_path)
                except RuntimeError:
                    _remove_registry_entries_without_dll()

        try:
            _run_regsvr32(False, dll_path)
        except Exception:
            # Restore a previous managed handler when registration of the new
            # DLL fails, rather than leaving the user with no working handler.
            if (
                previous_path is not None
                and _is_inside_install_directory(previous_path)
                and previous_path.is_file()
            ):
                try:
                    _run_regsvr32(False, previous_path)
                except RuntimeError:
                    _remove_registry_entries_without_dll()
            raise

        if not is_enabled():
            raise RuntimeError(
                "The DLL was registered, but Windows did not report the "
                "expected v1.1.0 handler registration."
            )

        shell_refreshed = _notify_shell_association_changed()
        refresh_note = (
            " Explorer was notified to reload thumbnail handlers and refresh "
            "its thumbnail cache."
            if shell_refreshed
            else " Windows could not be notified automatically; Explorer may "
            "need a manual refresh."
        )
        return (
            f"TexThumbnailProvider {VERSION} is enabled for the current Windows "
            "user. No administrator rights were required." + refresh_note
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
    """Unregister the provider and remove its installed per-user DLL."""
    _require_supported_windows()

    install_dir = _install_directory()
    registered_path = _registered_dll_path()
    paths_to_remove = []

    if (
        registered_path is not None
        and _is_inside_install_directory(registered_path)
    ):
        paths_to_remove.append(registered_path)
    else:
        # Cover both the current layout and the pre-versioned LtMAO layout.
        for candidate in (_target_dll(), _legacy_target_dll()):
            if candidate.is_file():
                paths_to_remove.append(candidate)

    unregister_path = paths_to_remove[0] if paths_to_remove else None
    if unregister_path is not None and unregister_path.is_file():
        try:
            _run_regsvr32(True, unregister_path)
        except RuntimeError:
            _remove_registry_entries_without_dll()
    else:
        _remove_registry_entries_without_dll()

    locked_paths = []
    for candidate in paths_to_remove:
        try:
            candidate.unlink(missing_ok=True)
        except PermissionError:
            # Windows may still have the module loaded in a thumbnail host.
            locked_paths.append(candidate)

        try:
            candidate.parent.rmdir()
        except OSError:
            pass

    if is_enabled():
        raise RuntimeError("TexThumbnailProvider is still registered after disabling.")

    try:
        install_dir.rmdir()
    except OSError:
        pass

    shell_refreshed = _notify_shell_association_changed()
    refresh_note = (
        " Explorer was notified to reload thumbnail handlers and invalidate "
        "its thumbnail cache."
        if shell_refreshed
        else " Windows could not be notified automatically; Explorer may "
        "need a manual refresh."
    )

    if locked_paths:
        return (
            "TexThumbnailProvider has been disabled and unregistered."
            + refresh_note
            + " Windows still has the DLL loaded, so its file could not be "
            "deleted yet: "
            + ", ".join(str(path) for path in locked_paths)
            + ". It can be removed after Explorer releases it."
        )

    return "TexThumbnailProvider has been disabled and its installed DLL removed." + refresh_note
