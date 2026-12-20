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


class GitHubRateLimitError(UpdaterError):
    """GitHub's REST API temporarily rejected requests due to rate limiting."""


def _json(url, params=None, headers=None):
    request_headers = dict(HEADERS)
    if headers:
        request_headers.update(headers)
    response = requests.get(
        url,
        params=params,
        headers=request_headers,
        timeout=(3, 8),
    )
    try:
        response.raise_for_status()
    except requests.HTTPError as error:
        if response.status_code in (403, 429):
            try:
                message = str(response.json().get("message", ""))
            except (ValueError, AttributeError):
                message = response.text
            if "rate limit" in message.casefold():
                raise GitHubRateLimitError(
                    "GitHub's REST API rate limit has been reached."
                ) from error
        raise
    return response.json()


def _version(sha):
    response = requests.get(f"{RAW}/{sha}/version", headers=HEADERS, timeout=(3, 8))
    response.raise_for_status()
    return response.text.strip()


def _branch_version():
    """Read the moving version file without consuming GitHub REST API quota."""
    url = (
        f"{RAW}/{quote(BRANCH, safe='')}/version"
        f"?cache_bust={time.time_ns()}"
    )
    response = requests.get(
        url,
        headers={
            **HEADERS,
            "Cache-Control": "no-cache, no-store, max-age=0",
            "Pragma": "no-cache",
        },
        timeout=(3, 8),
    )
    response.raise_for_status()
    return response.text.strip()


def _latest_version_commit_from_feed():
    """Resolve the latest version-file commit from GitHub's Atom feed."""
    import re
    import xml.etree.ElementTree as ET

    url = (
        f"https://github.com/{OWNER}/{REPO}/commits/{quote(BRANCH, safe='')}/version.atom"
        f"?cache_bust={time.time_ns()}"
    )
    response = requests.get(
        url,
        headers={
            **HEADERS,
            "Cache-Control": "no-cache, no-store, max-age=0",
            "Pragma": "no-cache",
        },
        timeout=(3, 8),
    )
    response.raise_for_status()
    root = ET.fromstring(response.content)
    namespace = {"atom": "http://www.w3.org/2005/Atom"}

    for entry in root.findall("atom:entry", namespace):
        candidates = [entry.findtext("atom:id", default="", namespaces=namespace)]
        candidates.extend(
            link.attrib.get("href", "")
            for link in entry.findall("atom:link", namespace)
        )
        for candidate in candidates:
            match = re.search(
                r"(?:Commit/|/commit/)([0-9a-f]{40})(?:$|[?#])",
                candidate,
                flags=re.IGNORECASE,
            )
            if match:
                return match.group(1)

    raise UpdaterError("GitHub's version history feed contained no commit SHA.")


def _release_from_feed(local_version, remote_version):
    """Build a safe full-snapshot release when REST API requests are rate-limited."""
    release_sha = _latest_version_commit_from_feed()
    feed_version = _version(release_sha)
    if not feed_version or feed_version != remote_version:
        raise UpdaterError(
            "The release history feed changed during the update check; retry later."
        )

    failed_marker = os.path.join(
        tempfile.gettempdir(),
        f"LtMAO-update-failed-{release_sha}.txt",
    )
    return {
        "local_version": local_version,
        "version": remote_version,
        "commit_sha": release_sha,
        "tree_sha": None,
        "branch_head_sha": None,
        "base_commit_sha": None,
        "base_tree_sha": None,
        "full_snapshot_fallback": True,
        "previous_failure": os.path.isfile(failed_marker),
    }


def check_for_update(local_version):
    """Check the tiny raw version file first; resolve release metadata only when needed."""
    local_version = str(local_version or "").strip()
    if not local_version:
        raise UpdaterError("The installed version file is missing or empty.")

    # This is a raw-content request, not a REST API request. Normal up-to-date
    # launches therefore do not consume the 60/hour unauthenticated API quota.
    remote_version = _branch_version()
    if not remote_version:
        raise UpdaterError("The latest GitHub version file is empty.")
    if remote_version == local_version:
        return None

    # A release is available. Resolve its immutable commit and version history.
    # If the REST API is temporarily rate-limited, fall back to the Atom feed and
    # a full snapshot of that exact release commit.
    try:
        branch_ref_url = (
            f"{API}/git/ref/heads/{quote(BRANCH, safe='')}"
            f"?cache_bust={time.time_ns()}"
        )
        branch_ref = _json(
            branch_ref_url,
            headers={
                "Cache-Control": "no-cache, no-store, max-age=0",
                "Pragma": "no-cache",
            },
        )
        expected_ref = f"refs/heads/{BRANCH}"
        if branch_ref.get("ref") != expected_ref:
            raise UpdaterError(
                f"GitHub returned an unexpected branch reference: {branch_ref.get('ref')!r}."
            )

        branch_object = branch_ref.get("object") or {}
        branch_head_sha = branch_object.get("sha")
        if branch_object.get("type") != "commit" or not branch_head_sha:
            raise UpdaterError("GitHub returned an invalid commit for the update branch.")

        commits = _json(
            f"{API}/commits",
            {"path": "version", "sha": branch_head_sha, "per_page": 100},
        )
        if not commits:
            raise UpdaterError("GitHub returned no version-file history.")
    except GitHubRateLimitError:
        return _release_from_feed(local_version, remote_version)

    latest = commits[0]
    release_sha = latest.get("sha")
    tree = latest.get("commit", {}).get("tree", {}).get("sha")
    if not release_sha or not tree:
        raise UpdaterError("GitHub returned incomplete release metadata.")

    release_version = _version(release_sha)
    if not release_version:
        raise UpdaterError("The latest GitHub version file is empty.")
    if release_version != remote_version:
        raise UpdaterError(
            "The update branch changed during the check; retry on the next launch."
        )

    base = None
    for commit in commits[1:]:
        old_sha = commit.get("sha")
        if old_sha and _version(old_sha) == local_version:
            base = commit
            break

    base_sha = base.get("sha") if base else None
    base_tree = base.get("commit", {}).get("tree", {}).get("sha") if base else None
    failed_marker = os.path.join(
        tempfile.gettempdir(),
        f"LtMAO-update-failed-{release_sha}.txt",
    )
    return {
        "local_version": local_version,
        "version": remote_version,
        "commit_sha": release_sha,
        "tree_sha": tree,
        "branch_head_sha": branch_head_sha,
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


UPDATER_HELPER_PATH = "src/LtMAO/updater_helper.ps1"


def _include_helper_in_plan(changed_paths, target_files):
    """Always stage the independent helper from the exact target release."""
    if target_files is None or UPDATER_HELPER_PATH not in target_files:
        raise UpdaterError("The target release does not contain the independent Windows update helper.")
    return sorted(set(changed_paths) | {UPDATER_HELPER_PATH})


def _select_helper_source(new_root):
    """Return only the helper downloaded from the target release snapshot."""
    staged_helper = Path(new_root) / UPDATER_HELPER_PATH
    if not staged_helper.is_file():
        raise UpdaterError("The independent Windows update helper is missing from the staged release.")
    return staged_helper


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
            except (requests.RequestException, GitHubRateLimitError) as error:
                _progress(progress_callback, f"Git tree lookup failed; using full snapshot: {error}")
                fallback = True

        if fallback:
            changed = _download_snapshot(release, new_root, progress_callback)
            deleted = []
        else:
            changed = _include_helper_in_plan(changed, target)
            _download_changed(release, changed, target, new_root, progress_callback)

        version_file = new_root / "version"
        if not version_file.is_file() or version_file.read_text(encoding="utf-8").strip() != release["version"]:
            raise UpdaterError("The staged version file is missing or does not match the release.")

        helper_source = _select_helper_source(new_root)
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

    # Record the launch environment before creating PowerShell. This remains
    # available even when PowerShell fails before it can execute the helper.
    try:
        with open(log_path, "w", encoding="utf-8") as log:
            log.write("LtMAO updater helper launch diagnostics\n")
            log.write(f"PowerShell: {powershell}\n")
            log.write(f"Helper script: {helper}\n")
            log.write(f"Manifest: {manifest}\n")
            log.write(f"Working directory: {install_root}\n")
    except OSError as error:
        raise UpdaterError(f"Could not create the updater launch log: {error}") from error

    # CREATE_NO_WINDOW supplies a usable hidden console for PowerShell. Do
    # not combine it with DETACHED_PROCESS: Windows ignores CREATE_NO_WINDOW
    # in that combination, and PowerShell may fail during host initialisation.
    flags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    )
    try:
        with open(log_path, "ab") as log:
            process = subprocess.Popen(
                [
                    powershell, "-NoLogo", "-NoProfile", "-NonInteractive",
                    "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                    "-File", helper, "-ManifestPath", manifest, "-ReadyFile", ready,
                ],
                cwd=install_root,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                close_fds=True,
                creationflags=flags,
            )
    except OSError as error:
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"Failed to create PowerShell process: {error!r}\n")
        raise UpdaterError(
            f"Windows PowerShell could not be started. Diagnostics: {log_path}"
        ) from error

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if os.path.isfile(ready):
            return process.pid
        if process.poll() is not None:
            break
        time.sleep(0.1)

    if os.path.isfile(ready):
        return process.pid

    return_code = process.poll()
    if return_code is None:
        with open(log_path, "a", encoding="utf-8") as log:
            log.write("PowerShell remained alive without acknowledging startup; terminating it.\n")
        try:
            process.terminate()
            process.wait(timeout=3)
        except Exception:
            try:
                process.kill()
                process.wait(timeout=2)
            except Exception:
                pass
        return_code = process.poll()

    try:
        details = Path(log_path).read_text(encoding="utf-8", errors="replace")[-3000:]
    except OSError:
        details = "The updater launch log could not be read."
    if not details.strip():
        details = "PowerShell produced no diagnostic output."

    if return_code is None:
        process_status = "the process could not be stopped"
    else:
        process_status = f"PowerShell exited with code {return_code}"

    raise UpdaterError(
        "The Windows update helper did not acknowledge startup within 15 seconds; "
        f"{process_status}. Diagnostics: {log_path}\n{details}"
    )

def discard_stage(stage_root):
    shutil.rmtree(stage_root, ignore_errors=True)
