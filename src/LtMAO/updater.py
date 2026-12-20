"""Version-boundary incremental updater for the portable LtMAO-nxt installation."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.parse import quote
import zipfile

import requests

OWNER = "BACKSTAB44"
REPO = "LtMAO"
BRANCH = "nxt"
API = f"https://api.github.com/repos/{OWNER}/{REPO}"
RAW = f"https://raw.githubusercontent.com/{OWNER}/{REPO}"
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "LtMAO-nxt-updater"}


class UpdaterError(RuntimeError):
    """The update could not be prepared or handed off safely."""


def _json(url, params=None):
    response = requests.get(url, params=params, headers=HEADERS, timeout=(3, 8))
    response.raise_for_status()
    return response.json()


def _version(sha):
    response = requests.get(f"{RAW}/{sha}/version", headers=HEADERS, timeout=(3, 8))
    response.raise_for_status()
    return response.text.strip()


def check_for_update(local_version):
    """Use the newest commit that changed the root version file as the release."""
    local_version = str(local_version or "").strip()
    if not local_version:
        raise UpdaterError("The installed version file is missing or empty.")

    commits = _json(
        f"{API}/commits",
        {"path": "version", "sha": BRANCH, "per_page": 100},
    )
    if not commits:
        raise UpdaterError("GitHub returned no version-file history.")

    latest = commits[0]
    sha = latest.get("sha")
    tree = latest.get("commit", {}).get("tree", {}).get("sha")
    if not sha or not tree:
        raise UpdaterError("GitHub returned incomplete release metadata.")

    remote_version = _version(sha)
    if not remote_version:
        raise UpdaterError("The latest GitHub version file is empty.")
    if remote_version == local_version:
        return None

    base = None
    for commit in commits[1:]:
        old_sha = commit.get("sha")
        if old_sha and _version(old_sha) == local_version:
            base = commit
            break

    base_sha = base.get("sha") if base else None
    base_tree = base.get("commit", {}).get("tree", {}).get("sha") if base else None
    failed_marker = os.path.join(tempfile.gettempdir(), f"LtMAO-update-failed-{sha}.txt")
    return {
        "local_version": local_version,
        "version": remote_version,
        "commit_sha": sha,
        "tree_sha": tree,
        "base_commit_sha": base_sha,
        "base_tree_sha": base_tree,
        "full_snapshot_fallback": not bool(base_tree),
        "previous_failure": os.path.isfile(failed_marker),
    }


def _safe_path(value):
    if not isinstance(value, str) or not value:
        raise UpdaterError("GitHub returned an empty file path.")
    value = value.replace("\\", "/")
    parts = value.split("/")
    if (
        value.startswith("/")
        or any(":" in part for part in parts)
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise UpdaterError(f"Unsafe repository path: {value}")
    # User settings, hashes, caches, and logs must never be updated.
    if parts[0].casefold() == "pref":
        return None
    return "/".join(parts)


def _tree_files(payload):
    if payload.get("truncated"):
        return None
    files = {}
    for entry in payload.get("tree", []):
        if entry.get("type") != "blob":
            continue
        path = _safe_path(entry.get("path"))
        if path is None:
            continue
        if entry.get("mode") not in ("100644", "100755"):
            raise UpdaterError(f"Unsupported repository file mode: {path}")
        files[path] = entry["sha"]
    return files


def _file_plan(old, new):
    old = {p: sha for p, sha in old.items() if _safe_path(p) is not None}
    new = {p: sha for p, sha in new.items() if _safe_path(p) is not None}
    changed = sorted(p for p, sha in new.items() if old.get(p) != sha)
    deleted = sorted(p for p in old if p not in new)
    return changed, deleted


def _blob_sha(data):
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def _select_helper_source(new_root, target_files, full_snapshot_fallback, installed_helper=None):
    """Use the incoming helper on first install/when changed; reuse it only when unchanged."""
    relative = "src/LtMAO/updater_helper.ps1"
    staged_helper = Path(new_root) / relative
    if staged_helper.is_file():
        return staged_helper

    if full_snapshot_fallback or target_files is None or relative not in target_files:
        raise UpdaterError("The target release does not contain the independent Windows update helper.")

    current_helper = Path(installed_helper) if installed_helper is not None else Path(__file__).with_name("updater_helper.ps1")
    if not current_helper.is_file():
        raise UpdaterError("The installed Windows update helper is missing and the release did not stage a replacement.")
    return current_helper


def _progress(callback, message):
    if callback:
        try:
            callback(message)
        except Exception:
            pass


def _download_changed(release, paths, target, new_root, callback):
    def download(path):
        url = f"{RAW}/{release['commit_sha']}/{quote(path, safe='/')}"
        response = requests.get(url, headers=HEADERS, timeout=(5, 90))
        response.raise_for_status()
        data = response.content
        if _blob_sha(data) != target[path]:
            raise UpdaterError(f"Git SHA verification failed for {path}.")
        output = new_root.joinpath(*path.split("/"))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
        return len(data)

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(download, path): path for path in paths}
        for index, future in enumerate(as_completed(futures), 1):
            path = futures[future]
            size = future.result()
            _progress(callback, f"Downloaded {index}/{len(paths)} changed files: {path} ({size:,} bytes).")


def _download_snapshot(release, new_root, callback):
    """Full ZIP fallback when release history or Git tree data is unavailable."""
    url = f"https://codeload.github.com/{OWNER}/{REPO}/zip/{release['commit_sha']}"
    archive_path = new_root.parent / "release.zip"
    response = requests.get(url, stream=True, timeout=(5, 90))
    response.raise_for_status()
    total = int(response.headers.get("Content-Length", 0) or 0)
    done = 0
    with archive_path.open("wb") as output:
        for chunk in response.iter_content(1024 * 1024):
            if chunk:
                output.write(chunk)
                done += len(chunk)
                if total:
                    _progress(callback, f"Downloading full snapshot: {done / total:.0%} ({done:,}/{total:,} bytes).")

    extracted = []
    try:
        with zipfile.ZipFile(archive_path) as archive:
            for item in archive.infolist():
                if item.is_dir():
                    continue
                parts = item.filename.replace("\\", "/").split("/")
                if len(parts) < 2:
                    continue
                relative = _safe_path("/".join(parts[1:]))
                if relative is None:
                    continue
                kind = (item.external_attr >> 16) & 0o170000
                if kind not in (0, 0o100000):
                    raise UpdaterError(f"Unsupported archive file type: {relative}")
                dest = new_root.joinpath(*relative.split("/"))
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as source, dest.open("wb") as output:
                    shutil.copyfileobj(source, output)
                extracted.append(relative)
    finally:
        archive_path.unlink(missing_ok=True)
    if not extracted:
        raise UpdaterError("The release archive contained no application files.")
    return sorted(extracted)


def prepare_update(release, install_root, progress_callback=None):
    """Download and verify update files in TEMP; never modify the live installation."""
    stage = Path(tempfile.mkdtemp(prefix="LtMAO-update-"))
    new_root = stage / "new"
    new_root.mkdir()
    try:
        changed, deleted = [], []
        fallback = bool(release.get("full_snapshot_fallback"))
        target = None
        if not fallback:
            try:
                target_tree = _json(f"{API}/git/trees/{release['tree_sha']}", {"recursive": "1"})
                base_tree = _json(f"{API}/git/trees/{release['base_tree_sha']}", {"recursive": "1"})
                target = _tree_files(target_tree)
                old = _tree_files(base_tree)
                if target is None or old is None:
                    fallback = True
                else:
                    changed, deleted = _file_plan(old, target)
            except requests.RequestException as error:
                _progress(progress_callback, f"Git tree lookup failed; using full snapshot: {error}")
                fallback = True

        if fallback:
            changed = _download_snapshot(release, new_root, progress_callback)
            deleted = []
        else:
            _download_changed(release, changed, target, new_root, progress_callback)

        version_file = new_root / "version"
        if not version_file.is_file() or version_file.read_text(encoding="utf-8").strip() != release["version"]:
            raise UpdaterError("The staged version file is missing or does not match the release.")

        helper_source = _select_helper_source(new_root, target, fallback)
        shutil.copy2(helper_source, stage / "ApplyUpdate.ps1")

        manifest = {
            "InstallRoot": os.path.abspath(install_root),
            "StageRoot": str(stage),
            "ParentPid": os.getpid(),
            "TargetVersion": release["version"],
            "TargetCommit": release["commit_sha"],
            "FailureMarker": os.path.join(tempfile.gettempdir(), f"LtMAO-update-failed-{release['commit_sha']}.txt"),
            "NewFiles": changed,
            "DeleteFiles": deleted,
        }
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        _progress(progress_callback, f"Update {release['version']} is staged and verified.")
        return str(stage)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def launch_update(stage_root):
    """Start the external Windows helper and require acknowledgement before GUI exit."""
    if os.name != "nt":
        raise UpdaterError("The portable updater can only run on Windows.")
    stage = os.path.abspath(stage_root)
    manifest = os.path.join(stage, "manifest.json")
    helper = os.path.join(stage, "ApplyUpdate.ps1")
    if not os.path.isfile(manifest) or not os.path.isfile(helper):
        raise UpdaterError("The staged update is incomplete.")

    system = os.environ.get("SystemRoot", r"C:\Windows")
    powershell = os.path.join(system, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if not os.path.isfile(powershell):
        raise UpdaterError("Windows PowerShell could not be found.")
    with open(manifest, encoding="utf-8") as source:
        install_root = json.load(source)["InstallRoot"]

    ready = os.path.join(stage, "helper-ready")
    Path(ready).unlink(missing_ok=True)
    log_path = os.path.join(tempfile.gettempdir(), "LtMAO-updater-launch.log")
    flags = (
        getattr(subprocess, "DETACHED_PROCESS", 8)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 512)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    )
    with open(log_path, "ab") as log:
        process = subprocess.Popen(
            [
                powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-WindowStyle", "Hidden", "-File", helper,
                "-ManifestPath", manifest, "-ReadyFile", ready,
            ],
            cwd=install_root, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            close_fds=True, creationflags=flags,
        )

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if os.path.isfile(ready):
            return process.pid
        if process.poll() is not None:
            break
        time.sleep(0.1)

    try:
        process.terminate()
        process.wait(timeout=2)
    except Exception:
        pass
    try:
        details = Path(log_path).read_text(encoding="utf-8", errors="replace")[-2000:]
    except OSError:
        details = ""
    raise UpdaterError("The Windows update helper did not acknowledge startup; the installation was not changed. " + details)


def discard_stage(stage_root):
    shutil.rmtree(stage_root, ignore_errors=True)
