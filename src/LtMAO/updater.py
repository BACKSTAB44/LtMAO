"""LtMAO self-updater.

How it works
------------
A *release* is the newest commit on the release branch that changed the
``version`` file. Updating means making the installation match the repository
exactly as it was at that commit - commits made after it (work in progress that
has not been released yet) are never installed.

Instead of downloading a whole zip, the updater

1. finds the release commit by reading the branch history over the git protocol
   (``find_release``) - never through GitHub's rate-limited REST API, which
   returns HTTP 403 for many users after a handful of requests,
2. reads every file's git blob hash from that commit's directory listing,
3. hashes the local files the same way git does and keeps only the files that
   are missing or different (``plan_update``), so a user who is a few releases
   behind downloads just the files that changed in between,
4. downloads those files from the commit itself (immutable URLs, so no stale
   CDN branch caches) and verifies every file against its blob hash
   (``stage_update``),
5. applies them once LtMAO has closed, because Windows will not overwrite
   running executables and DLLs (``launch_apply_helper``). The ``version`` file
   is written last, so an interrupted update is simply retried next time.

Nothing under ``pref/`` (settings, hashes, ...) is ever touched, and files are
only deleted if a previous update installed them and the new release dropped
them.
"""

import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote

from . import gitfetch

REPO = 'BACKSTAB44/LtMAO'
BRANCH = 'migration/python-3.14'
RAW_URL = 'https://raw.githubusercontent.com'
WEB_URL = 'https://github.com'

# Repository paths that are never installed or removed by the updater.
IGNORED_PREFIXES = ('.git/', '.github/', 'pref/')
VERSION_FILE = 'version'
STAGING_DIR = os.path.join('pref', 'update_staging')
MANIFEST_FILE = os.path.join('pref', 'update_manifest.json')
USER_AGENT = 'LtMAO-updater'
DOWNLOAD_WORKERS = 6
MIN_FREE_SPACE = 600 * 1024 * 1024
HISTORY_DEPTHS = (60, 400, 3000)
EARLIER_RELEASES = 8   # how many previous releases are consulted for removals
HASH_CACHE_FILE = os.path.join('pref', 'update_hashcache.json')
UPDATE_CHECK_CACHE_FILE = os.path.join('pref', 'update_check_cache.json')
_UPDATE_CHECK_CACHE_LOCK = threading.Lock()

_SHA_RE = re.compile(r'^[0-9a-f]{40}$')
_BAD_CHARS_RE = re.compile(r'[<>:"|?*\x00-\x1f\\]')


class UpdateError(Exception):
    """A problem the user can be told about in one sentence."""


class Release:
    def __init__(self, sha, version, description=''):
        self.sha = sha
        self.version = version
        self.description = description.strip() if isinstance(description, str) else ''
        # {path: {blob_sha, ...}} for files shipped by the few releases before
        # this one. Lets the updater remove files that were dropped even when
        # the install has no record of having received them.
        self.earlier_files = {}

    def __repr__(self):
        return f'Release(sha={self.sha[:8]}, version={self.version!r})'


class UpdatePlan:
    def __init__(self, release, downloads, deletes, manifest, unchanged):
        self.release = release
        self.downloads = downloads      # [(path, blob_sha)]
        self.deletes = deletes          # [path]
        self.manifest = manifest        # every installed path of the release
        self.unchanged = unchanged

    @property
    def is_empty(self):
        return not self.downloads and not self.deletes


# ---------------------------------------------------------------- basics

def read_version(root):
    try:
        with open(os.path.join(root, VERSION_FILE), 'r', encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return ''


def is_git_checkout(root):
    """Developers run from a git clone; the updater must never fight git."""
    return os.path.exists(os.path.join(root, '.git'))


def is_valid_repo_path(path):
    if not path or path.startswith('/') or path.endswith('/'):
        return False
    if _BAD_CHARS_RE.search(path):
        return False
    for part in path.split('/'):
        if part in ('', '.', '..') or part != part.rstrip(' .'):
            return False
    return True


def is_ignored(path):
    return path.startswith(IGNORED_PREFIXES)


def _parse_export_ignore_rules(content, scope):
    """Read export-ignore attributes from one .gitattributes file."""
    rules = []
    for raw_line in content.decode('utf-8', 'surrogateescape').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            fields = shlex.split(line, comments=False, posix=True)
        except ValueError as error:
            raise UpdateError(
                f'Could not parse .gitattributes in {scope or "repository root"}: {error}'
            )
        if len(fields) < 2:
            continue

        pattern = fields[0]
        has_state = False
        state = False
        for attribute in fields[1:]:
            if attribute == 'export-ignore' or attribute.startswith('export-ignore='):
                state = True
                has_state = True
            elif attribute == '-export-ignore' or attribute == '!export-ignore':
                state = False
                has_state = True
        if has_state:
            rules.append((scope, pattern, state))
    return rules


def _match_gitattributes_path(pattern, path):
    """Match slash-separated .gitattributes patterns without crossing '/'."""
    pattern_parts = pattern.split('/')
    path_parts = path.split('/')

    def match_parts(pattern_index, path_index):
        if pattern_index == len(pattern_parts):
            return path_index == len(path_parts)
        part = pattern_parts[pattern_index]
        if part == '**':
            return (
                match_parts(pattern_index + 1, path_index)
                or (
                    path_index < len(path_parts)
                    and match_parts(pattern_index, path_index + 1)
                )
            )
        return (
            path_index < len(path_parts)
            and fnmatch.fnmatchcase(path_parts[path_index], part)
            and match_parts(pattern_index + 1, path_index + 1)
        )

    return match_parts(0, 0)


def _export_ignore_rule_matches(path, is_directory, scope, pattern):
    """Apply Git's .gitattributes path anchoring and directory inheritance."""
    anchored = pattern.startswith('/')
    if anchored:
        pattern = pattern[1:]
    directory_only = pattern.endswith('/')
    if directory_only:
        pattern = pattern.rstrip('/')
    if not pattern:
        return False

    if scope:
        scope = scope.rstrip('/')
        if not path.startswith(scope + '/'):
            return False
        relative = path[len(scope) + 1:]
    else:
        relative = path.strip('/')

    parts = relative.split('/') if relative else []
    candidate_parts = (
        parts if is_directory or not directory_only else parts[:-1]
    )
    if not candidate_parts:
        return False

    # Most rules are plain names or paths. Compare those directly: wildcard
    # matching every file against every rule made "Update now" slow to start.
    literal = not ('*' in pattern or '?' in pattern or '[' in pattern)

    # A pattern without a slash is unanchored and matches a component at any
    # depth. A leading slash anchors even a slash-free pattern to this scope.
    if '/' not in pattern and not anchored:
        if literal:
            return pattern in candidate_parts
        return any(
            fnmatch.fnmatchcase(part, pattern)
            for part in candidate_parts
        )

    if literal:
        joined = '/'.join(candidate_parts)
        return joined == pattern or joined.startswith(pattern + '/')

    # Check each path prefix so a matching directory also excludes everything
    # beneath it, without letting '*' consume path separators.
    for end in range(1, len(candidate_parts) + 1):
        candidate = '/'.join(candidate_parts[:end])
        if _match_gitattributes_path(pattern, candidate):
            return True
    return False


def is_export_ignored(path, rules, is_directory=False):
    """Return whether export-ignore is set for a repository-relative path."""
    ignored = False
    for scope, pattern, state in rules:
        if _export_ignore_rule_matches(
            path.rstrip('/'),
            is_directory,
            scope,
            pattern,
        ):
            ignored = state
    return ignored


def is_batch_safe(path):
    return not any(c in path for c in '%!^&"\r\n')


def local_path(root, path):
    return os.path.join(root, *path.split('/'))


def git_blob_sha1(file_path):
    """SHA-1 exactly as git computes it for a blob (what the GitHub tree lists)."""
    digest = hashlib.sha1(b'blob %d\0' % os.path.getsize(file_path))
    with open(file_path, 'rb') as f:
        while True:
            block = f.read(1 << 20)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def bytes_blob_sha1(data):
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def to_human(size):
    size = float(size)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if size < 1024 or unit == 'GB':
            return f'{size:.0f} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= 1024


def _session():
    from . import http_client
    session = http_client.Session()
    session.headers.update({'User-Agent': USER_AGENT})
    return session


# ----------------------------------------------------- finding the release

def _load_update_check_cache(root):
    """Return the last branch SHA/version used by the lightweight startup check."""
    path = os.path.join(root, UPDATE_CHECK_CACHE_FILE)
    try:
        with open(path, 'r', encoding='utf-8') as source:
            data = json.load(source)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _save_update_check_cache(root, sha, version):
    """Persist the last successful check; failure to cache must not fail a check."""
    path = os.path.join(root, UPDATE_CHECK_CACHE_FILE)
    temporary = f'{path}.{threading.get_ident()}.tmp'
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with _UPDATE_CHECK_CACHE_LOCK:
            with open(temporary, 'w', encoding='utf-8') as output:
                json.dump({'sha': sha, 'version': version}, output)
            os.replace(temporary, path)
    except OSError:
        try:
            os.remove(temporary)
        except OSError:
            pass


def remote_branch_state(session=None, root=None):
    """Return (branch_sha, version) using the lightweight startup check.

    The SHA is useful to resolve the exact release commit later without
    issuing another branch lookup after the user accepts an update.
    """
    session = session or _session()
    root = os.path.abspath(root or os.getcwd())
    remote = gitfetch.GitRemote(session, f'{WEB_URL}/{REPO}.git', USER_AGENT)
    try:
        head = remote.ref_sha(f'refs/heads/{BRANCH}')
    except gitfetch.GitProtocolError as error:
        raise UpdateError(f'Could not read the LtMAO branch version: {error}')

    cache = _load_update_check_cache(root)
    cached_version = cache.get('version')
    if cache.get('sha') == head and isinstance(cached_version, str) and cached_version:
        return head, cached_version

    response = session.get(
        f'{RAW_URL}/{REPO}/{head}/{VERSION_FILE}',
        timeout=(5, 15),
    )
    response.raise_for_status()
    version = response.text.strip()
    if not version:
        raise UpdateError('The latest LtMAO version file is empty.')

    _save_update_check_cache(root, head, version)
    return head, version


def remote_branch_version(session=None, root=None):
    """Return only the current branch version (compatibility helper)."""
    return remote_branch_state(session, root)[1]

def _tree_lookup(objects, tree_sha, name):
    entry = objects.get(tree_sha)
    if entry is None or entry[0] != b'tree':
        return None
    for _mode, entry_name, sha in gitfetch.parse_tree(entry[1]):
        if entry_name == name:
            return sha
    return None


def _release_in_history(objects, head):
    """Walk the first-parent history from `head` and return the newest commit
    whose `version` file differs from its parent's, or None if the fetched
    history is too short to tell."""
    current = head
    while True:
        commit = objects.get(current)
        if commit is None or commit[0] != b'commit':
            return None
        tree, parents = gitfetch.parse_commit(commit[1])
        version_blob = _tree_lookup(objects, tree, VERSION_FILE)
        if version_blob is None:
            raise UpdateError('The release does not contain a version file.')
        if not parents:
            return current
        parent = objects.get(parents[0])
        if parent is None or parent[0] != b'commit':
            return None
        parent_tree, _ = gitfetch.parse_commit(parent[1])
        if _tree_lookup(objects, parent_tree, VERSION_FILE) != version_blob:
            return current
        current = parents[0]


def _read_gitattributes(objects, session, commit_sha, path, blob_sha, cache):
    """Read and verify one .gitattributes blob from the release commit.

    History is fetched with Git's blob:none filter, so file contents are
    normally absent from `objects`. Fetch only these small attribute files
    from the immutable commit URL instead of downloading all repository blobs.
    """
    if blob_sha in cache:
        return cache[blob_sha]
    blob = objects.get(blob_sha)
    if blob is not None:
        if blob[0] != b'blob':
            raise UpdateError(f'Could not read .gitattributes at {path}.')
        content = blob[1]
    else:
        try:
            response = session.get(
                f'{RAW_URL}/{REPO}/{commit_sha}/{quote(path)}',
                timeout=(5, 15),
            )
            response.raise_for_status()
            content = response.content
        except Exception as error:
            raise UpdateError(
                f'Could not read .gitattributes at {path}: {error}'
            )
    if bytes_blob_sha1(content) != blob_sha:
        raise UpdateError(f'.gitattributes failed verification: {path}')
    cache[blob_sha] = content
    return content


def read_release_tree(objects, commit_sha, session=None, attribute_cache=None,
                      walked=None):
    """Return {path: blob_sha} for every installable, exportable file.

    `walked` is a set shared between calls: folders already listed by an earlier
    call (same content, place and rules) are left out of the result.
    """
    session = session or _session()
    attribute_cache = attribute_cache if attribute_cache is not None else {}
    tree_sha, _ = gitfetch.parse_commit(objects[commit_sha][1])
    files = {}

    def walk(sha, prefix, inherited_rules):
        if walked is not None:
            key = (sha, prefix, tuple(inherited_rules))
            if key in walked:
                return
            walked.add(key)
        entry = objects.get(sha)
        if entry is None or entry[0] != b'tree':
            raise UpdateError('The release file list is incomplete.')

        entries = gitfetch.parse_tree(entry[1])
        rules = list(inherited_rules)
        # Load this directory's attributes before evaluating any of its files.
        # The attribute file itself can be export-ignored, but still governs
        # the contents of this tree.
        for mode, name, child in entries:
            if name == '.gitattributes' and mode in ('100644', '100755'):
                attribute_path = prefix + name
                content = _read_gitattributes(
                    objects,
                    session,
                    commit_sha,
                    attribute_path,
                    child,
                    attribute_cache,
                )
                rules.extend(_parse_export_ignore_rules(content, prefix))

        for mode, name, child in entries:
            path = prefix + name
            if mode == '40000':
                if (
                    not is_ignored(path + '/')
                    and not is_export_ignored(path, rules, is_directory=True)
                ):
                    walk(child, path + '/', rules)
            elif mode in ('100644', '100755'):
                if (
                    not is_ignored(path)
                    and not is_export_ignored(path, rules)
                    and is_valid_repo_path(path)
                ):
                    files[path] = child
            # symlinks (120000) and submodules (160000) are not installed

    walk(tree_sha, '', [])
    return files


def _earlier_release_files(objects, release_sha, limit=EARLIER_RELEASES, session=None, attribute_cache=None):
    """{path: {blob_sha}} over the `limit` releases before `release_sha`.
    Stops quietly when the fetched history runs out."""
    found = {}
    attribute_cache = attribute_cache if attribute_cache is not None else {}
    current = release_sha
    walked = set()   # most folders are identical from one release to the next
    try:
        for _ in range(limit):
            parents = gitfetch.parse_commit(objects[current][1])[1]
            if not parents:
                break
            current = _release_in_history(objects, parents[0])
            if not current:
                break
            files = read_release_tree(
                objects, current, session=session,
                attribute_cache=attribute_cache, walked=walked,
            )
            for path, blob in files.items():
                found.setdefault(path, set()).add(blob)
    except (KeyError, UpdateError, gitfetch.GitProtocolError):
        pass
    return found


def _commit_description(content):
    """Return the release commit's body, excluding its one-line subject."""
    _headers, separator, message = content.partition(b'\n\n')
    if not separator:
        return ''
    _subject, newline, description = message.partition(b'\n')
    if not newline:
        return ''
    return description.decode('utf-8', 'replace').strip()


def find_release(session=None, head=None):
    """Return (Release, {path: blob_sha}) for the newest release on the branch.

    The release is the last commit that changed `version`; later commits are
    unreleased work and are ignored.
    """
    session = session or _session()
    remote = gitfetch.GitRemote(session, f'{WEB_URL}/{REPO}.git', USER_AGENT)
    try:
        head = head or remote.ref_sha(f'refs/heads/{BRANCH}')

        # Ask for the two small files while the history downloads. Both are
        # checked against the release's own blob hashes before being trusted.
        # (`version` cannot differ between the release commit and the head.)
        from concurrent.futures import ThreadPoolExecutor
        pool = ThreadPoolExecutor(max_workers=2)
        version_request, attributes_request = [
            pool.submit(session.get, f'{RAW_URL}/{REPO}/{head}/{name}', timeout=(5, 15))
            for name in (VERSION_FILE, '.gitattributes')
        ]
        pool.shutdown(wait=False)

        sha = objects = None
        for depth in HISTORY_DEPTHS:
            objects = remote.fetch_history(head, depth)
            sha = _release_in_history(objects, head)
            if sha:
                break
    except gitfetch.GitProtocolError as error:
        raise UpdateError(f'Could not read the LtMAO release history: {error}')
    if not sha:
        raise UpdateError('Could not find the latest LtMAO release.')
    response = version_request.result()
    response.raise_for_status()
    version = response.text.strip()
    if not version:
        raise UpdateError('The latest release has an empty version file.')
    attribute_cache = {}
    try:
        attributes = attributes_request.result()
        attributes.raise_for_status()
        attribute_cache[bytes_blob_sha1(attributes.content)] = attributes.content
    except Exception:
        pass  # read_release_tree downloads it if it is needed
    tree = read_release_tree(objects, sha, session=session, attribute_cache=attribute_cache)
    # The version file we will install must be the one that was advertised.
    if bytes_blob_sha1(response.content) != tree.get(VERSION_FILE):
        raise UpdateError('The release version file failed verification.')
    commit_object = objects.get(sha)
    if commit_object is None or commit_object[0] != b'commit':
        raise UpdateError('The release commit is missing from the fetched history.')
    description = _commit_description(commit_object[1])
    release = Release(sha, version, description)
    release.earlier_files = _earlier_release_files(
        objects,
        sha,
        session=session,
        attribute_cache=attribute_cache,
    )
    return release, tree


# ------------------------------------------------------------------ planning

def load_manifest(root):
    try:
        with open(os.path.join(root, MANIFEST_FILE), 'r', encoding='utf-8') as f:
            data = json.load(f)
        return [p for p in data if isinstance(p, str)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _load_hash_cache(root):
    try:
        with open(os.path.join(root, HASH_CACHE_FILE), 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_hash_cache(root, cache):
    try:
        os.makedirs(os.path.join(root, 'pref'), exist_ok=True)
        temporary = os.path.join(root, HASH_CACHE_FILE + '.tmp')
        with open(temporary, 'w', encoding='utf-8') as f:
            json.dump(cache, f)
        os.replace(temporary, os.path.join(root, HASH_CACHE_FILE))
    except OSError:
        pass  # the cache only saves time


def local_blob_hashes(root, paths, progress=None):
    """Git blob hash of each existing file in `paths` (None when missing).

    Hashes are cached by (size, modification time), so after the first run only
    files that changed are read again.
    """
    cache = _load_hash_cache(root)
    result = {}
    to_hash = []
    for path in paths:
        target = local_path(root, path)
        try:
            stat = os.stat(target)
        except OSError:
            result[path] = None
            continue
        if not os.path.isfile(target):
            result[path] = None
            continue
        entry = cache.get(path)
        if entry and entry[0] == stat.st_size and entry[1] == stat.st_mtime_ns:
            result[path] = entry[2]
        else:
            to_hash.append((path, target, stat.st_size, stat.st_mtime_ns))

    def hash_one(item):
        path, target, size, mtime = item
        try:
            return path, size, mtime, git_blob_sha1(target)
        except OSError:
            return path, size, mtime, None

    if to_hash:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            for done, (path, size, mtime, digest) in enumerate(pool.map(hash_one, to_hash), 1):
                result[path] = digest
                if digest:
                    cache[path] = [size, mtime, digest]
                if progress and done % 200 == 0:
                    progress(f'Comparing files: {done}/{len(to_hash)}')
        _save_hash_cache(root, cache)
    return result


def plan_update(root, release, tree, progress=None):
    """Work out which files must be downloaded or removed: only files that are
    missing or whose git blob hash differs from the release."""
    paths = sorted(tree)
    local = local_blob_hashes(root, paths, progress)
    downloads = [(p, tree[p]) for p in paths if local.get(p) != tree[p]]
    unchanged = len(paths) - len(downloads)

    old_manifest = load_manifest(root)
    deletes = [
        path for path in old_manifest
        if path not in tree
        and not is_ignored(path)
        and is_valid_repo_path(path)
        and is_batch_safe(path)
        and os.path.isfile(local_path(root, path))
    ]

    # Files that earlier releases shipped and this one dropped are removed too,
    # even when the install has no record of them (no manifest yet, or it
    # skipped the release that had them). Only if the file on disk is still
    # exactly what was shipped, so user-made or edited files are left alone.
    known = set(deletes)
    candidates = [
        path for path in sorted(getattr(release, 'earlier_files', {}))
        if path not in tree and path not in known
        and not is_ignored(path)
        and is_valid_repo_path(path)
        and is_batch_safe(path)
        and os.path.isfile(local_path(root, path))
    ]
    if candidates:
        on_disk = local_blob_hashes(root, candidates)
        for path in candidates:
            if on_disk.get(path) in release.earlier_files[path]:
                deletes.append(path)
    return UpdatePlan(release, downloads, sorted(deletes), paths, unchanged)


# ------------------------------------------------------------------- staging

def staging_root(root):
    return os.path.join(root, STAGING_DIR)


def stage_dir(root, sha):
    return os.path.join(staging_root(root), sha)


def _staged_path(directory, path):
    if path == VERSION_FILE:
        return os.path.join(directory, 'version.new')
    return local_path(os.path.join(directory, 'files'), path)


def _download_file(session, sha, path, expected_sha, destination):
    url = f'{RAW_URL}/{REPO}/{sha}/{quote(path)}'
    last_error = None
    for attempt in range(3):
        try:
            response = session.get(url, timeout=(10, 60))
            response.raise_for_status()
            data = response.content
            if bytes_blob_sha1(data) != expected_sha:
                raise UpdateError(f'Downloaded file failed verification: {path}')
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            part = destination + '.part'
            with open(part, 'wb') as f:
                f.write(data)
            os.replace(part, destination)
            return len(data)
        except Exception as error:
            last_error = error
            if attempt < 2:
                time.sleep(1 + attempt)
    raise UpdateError(f'Could not download {path}: {last_error}')


def stage_update(root, plan, session=None, progress=None):
    """Download and verify every changed file into the staging folder. The
    installation itself is not modified."""
    session = session or _session()
    release = plan.release
    directory = stage_dir(root, release.sha)

    os.makedirs(os.path.join(root, 'pref'), exist_ok=True)
    if shutil.disk_usage(os.path.join(root, 'pref')).free < MIN_FREE_SPACE:
        raise UpdateError('Not enough free disk space to download the update.')

    # Drop leftovers of older, unfinished updates.
    parent = staging_root(root)
    if os.path.isdir(parent):
        for name in os.listdir(parent):
            if name != release.sha:
                shutil.rmtree(os.path.join(parent, name), ignore_errors=True)
    ready_marker = os.path.join(directory, 'ready.json')
    if os.path.exists(ready_marker):
        os.remove(ready_marker)
    os.makedirs(os.path.join(directory, 'files'), exist_ok=True)

    todo = []
    for path, blob_sha in plan.downloads:
        destination = _staged_path(directory, path)
        # Resume: keep files that an interrupted run already verified.
        try:
            if os.path.isfile(destination) and git_blob_sha1(destination) == blob_sha:
                continue
        except OSError:
            pass
        todo.append((path, blob_sha, destination))

    lock = threading.Lock()
    state = {'files': 0, 'bytes': 0, 'last': 0.0}

    def run(item):
        path, blob_sha, destination = item
        size = _download_file(session, release.sha, path, blob_sha, destination)
        with lock:
            state['files'] += 1
            state['bytes'] += size
            now = time.monotonic()
            if progress and now - state['last'] >= 1.0:
                state['last'] = now
                progress(
                    f'Downloading update: {state["files"]}/{len(todo)} files '
                    f'({to_human(state["bytes"])})'
                )

    if todo:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
            for future in [pool.submit(run, item) for item in todo]:
                future.result()  # re-raises the first failure

    with open(os.path.join(directory, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(plan.manifest, f)
    with open(os.path.join(directory, 'delete.txt'), 'w', encoding='utf-8', newline='') as f:
        f.write(''.join(p.replace('/', '\\') + '\r\n' for p in plan.deletes))
    with open(os.path.join(directory, 'update_notice.json'), 'w', encoding='utf-8') as f:
        json.dump(
            {'version': release.version, 'description': release.description},
            f,
            ensure_ascii=False,
        )
    files = {}
    for path, _blob in plan.downloads:
        files[path] = os.path.getsize(_staged_path(directory, path))
    with open(ready_marker, 'w', encoding='utf-8') as f:
        json.dump({
            'sha': release.sha,
            'version': release.version,
            'description': release.description,
            'files': files,
        }, f)
    return directory


def find_ready_update(root):
    """Return (Release, stage_directory) for a complete, intact staged update."""
    parent = staging_root(root)
    if not os.path.isdir(parent):
        return None
    for sha in os.listdir(parent):
        directory = os.path.join(parent, sha)
        try:
            with open(os.path.join(directory, 'ready.json'), 'r', encoding='utf-8') as f:
                info = json.load(f)
            if info.get('sha') != sha or not _SHA_RE.match(sha):
                continue
            files = info.get('files', {})
            if all(
                os.path.isfile(_staged_path(directory, path))
                and os.path.getsize(_staged_path(directory, path)) == size
                for path, size in files.items()
            ):
                release = Release(
                    sha,
                    info.get('version', ''),
                    info.get('description', ''),
                )
                # Older staged updates predate the notice file. Recreate it
                # from their verified release metadata before applying them.
                with open(
                    os.path.join(directory, 'update_notice.json'),
                    'w',
                    encoding='utf-8',
                ) as notice:
                    json.dump(
                        {
                            'version': release.version,
                            'description': release.description,
                        },
                        notice,
                        ensure_ascii=False,
                    )
                return release, directory
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return None


# ------------------------------------------------------------------ applying

def build_helper_script(root, directory, pid, version):
    """Batch script that waits for LtMAO to exit, copies the staged files in,
    and starts LtMAO again. `version` is copied last on purpose."""
    def esc(value):
        return str(value).replace('%', '%%')

    # robocopy can give ROOT the attributes of the staging folder, which
    # unhides a hidden install folder. Note them now and set them again at the end.
    attributes = getattr(os.stat(root), 'st_file_attributes', 0)
    keep = ' '.join(
        flag for bit, flag in (
            (stat.FILE_ATTRIBUTE_HIDDEN, '+H'),
            (stat.FILE_ATTRIBUTE_SYSTEM, '+S'),
        ) if attributes & bit
    )

    lines = [
        '@echo off',
        'chcp 65001 >nul',
        'setlocal',
        f'title Updating LtMAO to {esc(version)}',
        f'set "ROOT={esc(root)}"',
        f'set "STAGE={esc(directory)}"',
        f'set "PID={int(pid)}"',
        'set /a TRIES=0',
        'echo Updating LtMAO to ' + esc(version) + '. Please wait, LtMAO restarts when this is done.',
        ':wait',
        'tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul',
        'if errorlevel 1 goto copy',
        'set /a TRIES+=1',
        'if %TRIES% GEQ 60 goto copy',
        'timeout /t 1 /nobreak >nul',
        'goto wait',
        ':copy',
        'if not exist "%STAGE%\\files" mkdir "%STAGE%\\files"',
        'robocopy "%STAGE%\\files" "%ROOT%" /E /COPY:DAT /DCOPY:T /R:30 /W:1 /NFL /NDL /NJH /NJS /NP >nul',
        'if errorlevel 8 goto fail',
        'if exist "%STAGE%\\delete.txt" for /f "usebackq delims=" %%F in ("%STAGE%\\delete.txt") do if exist "%ROOT%\\%%F" del /F /Q "%ROOT%\\%%F" >nul 2>&1',
        'if not exist "%ROOT%\\pref" mkdir "%ROOT%\\pref"',
        'copy /Y "%STAGE%\\manifest.json" "%ROOT%\\pref\\update_manifest.json" >nul',
        # Publish the notice only for a real version-changing update.
        # The version file is still copied last, as the update's commit marker.
        'if exist "%STAGE%\\version.new" copy /Y "%STAGE%\\update_notice.json" "%ROOT%\\pref\\update_notice.json.tmp" >nul',
        'if exist "%STAGE%\\version.new" if errorlevel 1 goto fail',
        'if exist "%STAGE%\\version.new" move /Y "%ROOT%\\pref\\update_notice.json.tmp" "%ROOT%\\pref\\update_notice.json" >nul',
        'if exist "%STAGE%\\version.new" if errorlevel 1 goto fail',
        'if exist "%STAGE%\\version.new" copy /Y "%STAGE%\\version.new" "%ROOT%\\version" >nul',
        'if exist "%STAGE%\\version.new" if errorlevel 1 goto fail',
        'rmdir /S /Q "%STAGE%" >nul 2>&1',
        'cd /d "%ROOT%"',
        'if exist "%ROOT%\\LtMAO.exe" (start "" "%ROOT%\\LtMAO.exe") else (start "" "%ROOT%\\cpy\\pythonw.exe" "%ROOT%\\src\\gui.py")',
        'goto end',
        ':fail',
        'echo.',
        'echo The update could not be completed. Nothing was lost: LtMAO will try again',
        'echo the next time it starts. Close other programs that use LtMAO and start it again.',
        'pause',
        'cd /d "%ROOT%"',
        'if exist "%ROOT%\\LtMAO.exe" (start "" "%ROOT%\\LtMAO.exe") else (start "" "%ROOT%\\cpy\\pythonw.exe" "%ROOT%\\src\\gui.py")',
        ':end',
        *([f'attrib {keep} "%ROOT%"'] if keep else []),
        '(goto) 2>nul & del "%~f0" & exit',
    ]
    return '\r\n'.join(lines) + '\r\n'


def launch_apply_helper(root, directory, version):
    """Start the detached helper that finishes the update after LtMAO exits."""
    if os.name != 'nt':
        raise UpdateError('Applying updates is only supported on Windows.')
    script = build_helper_script(root, directory, os.getpid(), version)
    handle, script_path = tempfile.mkstemp(prefix='ltmao_update_', suffix='.bat')
    with os.fdopen(handle, 'w', encoding='utf-8', newline='') as f:
        f.write(script)
    subprocess.Popen(
        ['cmd.exe', '/c', script_path],
        creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0),
        close_fds=True,
        cwd=tempfile.gettempdir(),
    )


# ---------------------------------------------------------------- high level

def prepare_update(root, repair=False, session=None, progress=None, prepared=None):
    """Find the newest release and stage whatever is needed to install it.

    Returns (release, stage_directory), or (release, None) when this
    installation already is that release (and `repair` is off).
    """
    session = session or _session()
    if is_git_checkout(root):
        raise UpdateError(
            'This LtMAO is a git checkout; update it with "git pull" instead.'
        )
    release, tree = prepared if prepared is not None else find_release(session)
    local_version = read_version(root)
    if local_version == release.version and not repair:
        return release, None
    plan = plan_update(root, release, tree, progress)
    if progress:
        progress(
            f'Update {release.version}: {len(plan.downloads)} changed file(s) to '
            f'download, {plan.unchanged} already up to date.'
        )
    if local_version != release.version and VERSION_FILE not in {p for p, _ in plan.downloads}:
        plan.downloads.append((VERSION_FILE, tree[VERSION_FILE]))
    if plan.is_empty:
        return release, None
    return release, stage_update(root, plan, session, progress)
