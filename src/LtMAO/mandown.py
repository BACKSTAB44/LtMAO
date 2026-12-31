"""mandown: download the files of any League patch from Riot's servers.

The list of patches comes from Morilli/riot-manifests, the manifest and the
bundles from Riot's CDN (the same sources as Morilli's ManifestDownloader and
the mandown tool of LtMAO-pan). To keep downloads short:
  - only the chunks of the chosen files are fetched, as byte ranges of the
    bundles, never whole bundles;
  - chunks already on disk are verified and kept, so an interrupted download
    continues and an older copy is only patched;
  - a chunk used in several places is fetched once;
  - several connections run at the same time and are reused.
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
from bisect import bisect_right
from collections import OrderedDict, deque
from urllib.parse import urlsplit

import pyzstd

from . import gitfetch, http_client
from .pyRitoFile import manifest as rman

local_dir = './pref/mandown'
cache_dir = f'{local_dir}/cache'
patches_file = f'{local_dir}/patches.json'
records_file = f'{local_dir}/downloaded.json'

REPO_URL = 'https://github.com/Morilli/riot-manifests'
RAW_URL = 'https://raw.githubusercontent.com/Morilli/riot-manifests'
BUNDLE_URL = 'https://lol.dyn.riotcdn.net/channels/public/bundles'

CONNECTIONS = 8
TIMEOUT = (15, 60)                   # connect, read
ATTEMPTS = 5                         # per request
MAX_FAILED_REQUESTS = 3              # then the whole download stops
MAX_REQUEST = 1024 * 1024            # bytes asked for at once
MAX_RANGES = 100                     # byte ranges in one request
MERGE_GAP = 1024                     # fetch gaps this small instead of splitting
MAX_OPEN_FILES = 32
CHECK_THREADS = 2
PART = '.part'                       # ending of files that are not complete

_session = None


class Cancelled(Exception):
    pass


def session():
    global _session
    if _session is None:
        _session = http_client.Session()
    return _session


def human_size(size):
    for unit in ('B', 'KB', 'MB'):
        if size < 1024:
            return f'{size:.0f} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= 1024
    return f'{size:.2f} GB'


def _read_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as file:
            return json.load(file)
    except (OSError, ValueError):
        return None


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.tmp', 'w', encoding='utf-8') as file:
        json.dump(data, file, separators=(',', ':'))
    os.replace(path + '.tmp', path)


# ------------------------------------------------------------------- patches

def _patch_key(patch):
    return [int(number) if number.isdigit() else 0 for number in patch.split('.')]


def _list_patches(objects, commit):
    """{region: [patch, ...]}, newest first, from the repository's folders."""
    def folder(sha):
        if sha not in objects:
            return {}
        return {name: child for _, name, child in gitfetch.parse_tree(objects[sha][1])}

    root = folder(gitfetch.parse_commit(objects[commit][1])[0])
    regions = {}
    for region, sha in sorted(folder(root.get('LoL')).items()):
        client = folder(folder(folder(sha).get('windows')).get('lol-game-client'))
        patches = [name[:-4] for name in client if name.endswith('.txt')]
        if patches:
            regions[region] = sorted(patches, key=_patch_key, reverse=True)
    return regions


def sync_patches():
    """{'commit': sha, 'regions': {region: [patch, ...]}}.

    Uses the git protocol, which has no hourly request limit, and downloads the
    folder listings only when the repository changed.
    """
    saved = _read_json(patches_file)
    try:
        remote = gitfetch.GitRemote(session(), REPO_URL, 'LtMAO')
        commit = remote.ref_sha('refs/heads/master')
        if saved and saved.get('commit') == commit:
            return saved
        regions = _list_patches(remote.fetch_history(commit, 1), commit)
        if not regions:
            raise ValueError('No patches found in the repository.')
        saved = {'commit': commit, 'regions': regions}
        _write_json(patches_file, saved)
    except Exception as error:
        if not saved:
            raise
        print(f'mandown: Error: Could not update the patch list, using the saved one: {error}')
    return saved


def load_manifest(commit, region, patch):
    """Download (once) and parse the manifest of one patch."""
    response = session().get(
        f'{RAW_URL}/{commit}/LoL/{region}/windows/lol-game-client/{patch}.txt',
        timeout=TIMEOUT)
    response.raise_for_status()
    url = response.text.strip()
    parts = urlsplit(url)
    name = parts.path.rsplit('/', 1)[-1]
    if not (parts.scheme == 'https'
            and (parts.hostname or '').endswith('.riotcdn.net')
            and re.fullmatch(r'[0-9A-Fa-f]{1,32}\.manifest', name)):
        raise ValueError(f'Not a Riot manifest address: {url[:200]}')

    path = f'{cache_dir}/{name}'
    try:
        manifest = rman.read(_manifest_data(url, path))
    except Exception:
        if os.path.exists(path):
            os.remove(path)    # damaged: download it again next time
        raise
    manifest.url, manifest.path = url, path
    return manifest


def _manifest_data(url, path):
    """The manifest file, downloaded unless it is in the cache."""
    if not os.path.exists(path):
        print(f'mandown: Downloading: {os.path.basename(path)}')
        response = session().get(url, timeout=TIMEOUT)
        response.raise_for_status()
        os.makedirs(cache_dir, exist_ok=True)
        with open(path + PART, 'wb') as file:
            file.write(response.content)
        os.replace(path + PART, path)
    with open(path, 'rb') as file:
        return file.read()


def cache_size():
    total = 0
    for root, _, files in os.walk(cache_dir):
        for name in files:
            total += os.path.getsize(os.path.join(root, name))
    return total


def clear_cache():
    shutil.rmtree(cache_dir, ignore_errors=True)


# ------------------------------------------------------------------ download

class Progress:
    """Shared between a download and whoever watches it."""

    def __init__(self):
        self.cancel = threading.Event()
        self.phase = ''
        self.done = 0
        self.total = 0
        self._lock = threading.Lock()

    def start(self, phase, total):
        self.phase, self.done, self.total = phase, 0, total

    def add(self, size):
        with self._lock:
            self.done += size


class _Output:
    def __init__(self, name, path, size):
        self.name = name          # path inside the game
        self.path = path          # path on disk
        self.size = size
        self.missing = []         # [(chunk id, offset)]
        self.pending = 0          # chunk writes still to come
        self.sized = False
        self.record = None        # kept for files that cannot be verified


def _output_path(output_dir, name):
    # Names come from the network: they must stay inside the output folder.
    parts = name.split('/')
    if any(part in ('', '.', '..') or ':' in part or '\\' in part for part in parts):
        raise ValueError(f'Unsafe file name in the manifest: {name[:200]}')
    return os.path.join(output_dir, *parts)


def _record_key(path):
    return os.path.normcase(os.path.abspath(path))


def _check(output, layout, hash_type, records, progress):
    """Find the chunks of `output` that have to be downloaded.

    Returns True if the file is complete and can be left alone.
    """
    source = output.path
    if not os.path.isfile(source):
        source += PART    # left by an interrupted download
    if not os.path.isfile(source):
        output.missing = [(chunk_id, offset) for chunk_id, offset, _ in layout]
        return False

    status = os.stat(source)
    if (output.record and source == output.path
            and records.get(_record_key(source))
            == [status.st_size, status.st_mtime_ns, output.record]):
        progress.add(output.size)
        return True
    if output.record:
        output.missing = [(chunk_id, offset) for chunk_id, offset, _ in layout]
        progress.add(output.size)
    else:
        with open(source, 'rb') as file:
            for chunk_id, offset, size in layout:
                if progress.cancel.is_set():
                    raise Cancelled
                good = False
                if offset + size <= status.st_size:
                    file.seek(offset)
                    good = rman.chunk_matches(file.read(size), chunk_id, hash_type)
                if not good:
                    output.missing.append((chunk_id, offset))
                progress.add(size)
    if source == output.path:
        if not output.missing and status.st_size == output.size:
            return True
        os.replace(output.path, output.path + PART)    # incomplete from here on
    return False


def _run_threads(count, target):
    threads = [threading.Thread(target=target, daemon=True) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def _check_all(items, records, progress):
    """_check() every (output, layout, hash type); returns those with work."""
    existing = sum(
        output.size for output, _, _ in items
        if os.path.isfile(output.path) or os.path.isfile(output.path + PART))
    if existing:
        print(f'mandown: Checking {human_size(existing)} of existing files.')
    progress.start('Checking', existing)
    queue = deque(enumerate(items))
    unfinished, errors = [], []

    def work():
        while not errors and not progress.cancel.is_set():
            try:
                index, (output, layout, hash_type) = queue.popleft()
            except IndexError:
                return
            try:
                if not _check(output, layout, hash_type, records, progress):
                    unfinished.append((index, output))
            except Cancelled:
                return
            except Exception as error:
                errors.append(error)

    _run_threads(min(CHECK_THREADS, len(items)), work)
    if errors:
        raise errors[0]
    if progress.cancel.is_set():
        raise Cancelled
    return [output for _, output in sorted(unfinished)]


def _requests(bundle_id, chunks):
    """Split the wanted chunks of one bundle into requests.

    chunks: [(offset, compressed size, size, chunk id, targets)]
    Yields (bundle id, [[start, end] byte ranges], chunks).
    """
    chunks.sort(key=lambda chunk: chunk[0])
    spans, batch, size = [], [], 0
    for chunk in chunks:
        start, end = chunk[0], chunk[0] + chunk[1]
        merge = bool(spans) and start - spans[-1][1] <= MERGE_GAP
        if batch and (size + chunk[1] > MAX_REQUEST or (not merge and len(spans) >= MAX_RANGES)):
            yield bundle_id, spans, batch
            spans, batch, size, merge = [], [], 0, False
        if merge:
            size += end - spans[-1][1]
            spans[-1][1] = end
        else:
            size += chunk[1]
            spans.append([start, end])
        batch.append(chunk)
    if batch:
        yield bundle_id, spans, batch


def _content_range(value):
    match = re.search(r'bytes\s+(\d+)-(\d+)', value)
    if match is None:
        raise ValueError('The server sent a part without its position.')
    return int(match[1]), int(match[2]) + 1


def _segments(status, headers, body):
    """[(position in the bundle, bytes)] of a reply to a range request."""
    view = memoryview(body)
    if status == 200:    # the server sent the whole bundle
        return [(0, view)]
    if not headers.get_content_type() == 'multipart/byteranges':
        return [(_content_range(headers.get('Content-Range', ''))[0], view)]
    delimiter = b'--' + headers.get_param('boundary').encode('ascii')
    segments = []
    position = 0
    while True:
        position = body.find(delimiter, position)
        if position < 0:
            break
        position += len(delimiter)
        if body[position:position + 2] == b'--':
            break
        data = body.find(b'\r\n\r\n', position) + 4
        start, end = _content_range(body[position:data].decode('latin-1'))
        segments.append((start, view[data:data + end - start]))
        position = data + end - start
    segments.sort(key=lambda segment: segment[0])
    return segments


def _fetch(bundle_id, spans, chunks, progress):
    """Download and decompress `chunks`; returns their data in order."""
    wanted = sum(end - start for start, end in spans)
    counted = 0
    try:
        ranges = ','.join(f'{start}-{end - 1}' for start, end in spans)
        with session().get(
            f'{BUNDLE_URL}/{bundle_id:016X}.bundle',
            headers={'Range': f'bytes={ranges}', 'Accept-Encoding': 'identity'},
            stream=True, timeout=TIMEOUT,
        ) as response:
            response.raise_for_status()
            body = bytearray()
            for block in response.iter_content(32 * 1024):
                if progress.cancel.is_set():
                    raise Cancelled
                body += block
                step = min(len(block), wanted - counted)
                counted += step
                progress.add(step)
        segments = _segments(response.status_code, response.headers, body)
        starts = [start for start, _ in segments]
        blocks = []
        for offset, compressed_size, size, chunk_id, _ in chunks:
            index = bisect_right(starts, offset) - 1
            data = b''
            if index >= 0:
                start, segment = segments[index]
                data = segment[offset - start:offset - start + compressed_size]
            if len(data) != compressed_size:
                raise ValueError('The server did not send everything asked for.')
            block = pyzstd.decompress(data)
            if len(block) != size:
                raise ValueError(f'Chunk {chunk_id:016X} has the wrong size.')
            blocks.append(block)
        progress.add(wanted - counted)
        return blocks
    except BaseException:
        progress.add(-counted)
        raise


class _Writer:
    """Writes chunks into the output files, keeping a few of them open."""

    def __init__(self, records):
        self.lock = threading.Lock()
        self.files = OrderedDict()
        self.records = records
        self.finished = 0

    def handle(self, output):
        file = self.files.pop(output, None)
        if file is None:
            if len(self.files) >= MAX_OPEN_FILES:
                self.files.popitem(last=False)[1].close()
            path = output.path + PART
            os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
            file = open(path, 'r+b' if os.path.exists(path) else 'w+b')
            if not output.sized:
                file.truncate(output.size)
                output.sized = True
        self.files[output] = file
        return file

    def write(self, output, offset, data):
        file = self.handle(output)
        file.seek(offset)
        file.write(data)
        output.pending -= 1
        if not output.pending:
            self.finish(output)

    def finish(self, output):
        self.handle(output).close()
        del self.files[output]
        os.replace(output.path + PART, output.path)
        if output.record:
            status = os.stat(output.path)
            self.records[_record_key(output.path)] = [
                status.st_size, status.st_mtime_ns, output.record]
        self.finished += 1
        print(f'mandown: Finish: Download {output.name} ({human_size(output.size)})')

    def close(self):
        with self.lock:
            for file in self.files.values():
                file.close()
            self.files.clear()


def download(manifest, files, output_dir, progress):
    """Bring `files` of `manifest` up to date in `output_dir`.

    Returns True when all of them are complete. Raises Cancelled.
    """
    started = time.perf_counter()
    print(f'mandown: Start: Download {len(files)} files to {output_dir}')
    progress.start('Preparing', 0)
    file_chunks, locations = rman.read_chunks(
        _manifest_data(manifest.url, manifest.path), files)

    records = _read_json(records_file) or {}
    items = []
    unverifiable = False
    seen = set()
    for file, chunk_ids in zip(files, file_chunks):
        layout = []
        offset = 0
        for chunk_id in chunk_ids:
            location = locations.get(chunk_id)
            if location is None:
                raise ValueError(f'The manifest lacks a chunk of {file.path}.')
            layout.append((chunk_id, offset, location[3]))
            offset += location[3]
        if file.path in seen:
            continue
        seen.add(file.path)
        output = _Output(file.path, _output_path(output_dir, file.path), offset)
        if file.hash_type == rman.HASH_BLAKE3:
            unverifiable = True
            output.record = hashlib.sha1(
                b''.join(chunk_id.to_bytes(8, 'little') for chunk_id in chunk_ids)
            ).hexdigest()
        items.append((output, layout, file.hash_type))
    if unverifiable:
        print('mandown: These files use BLAKE3, which cannot be verified here: '
              'existing copies that LtMAO did not download itself are downloaded again.')

    outputs = _check_all(items, records, progress)
    skipped = len(items) - len(outputs)
    if skipped:
        print(f'mandown: Already up to date: {skipped} of {len(items)} files.')

    # Which bytes of which bundles are needed, in the order of the files.
    targets = {}
    for output in outputs:
        output.pending = len(output.missing)
        for chunk_id, offset in output.missing:
            targets.setdefault(chunk_id, []).append((output, offset))
        output.missing = None
    bundles = {}
    for chunk_id, places in targets.items():
        bundle_id, offset, compressed_size, size = locations[chunk_id]
        bundles.setdefault(bundle_id, []).append(
            (offset, compressed_size, size, chunk_id, places))
    del locations
    requests = deque(
        request for bundle_id, chunks in bundles.items()
        for request in _requests(bundle_id, chunks))
    total = sum(end - start for _, spans, _ in requests for start, end in spans)
    progress.start('Downloading', total)
    if requests:
        print(f'mandown: Downloading {human_size(total)} for {len(outputs)} files.')

    writer = _Writer(records)
    failed, fatal = [], []

    def work():
        while not fatal and len(failed) < MAX_FAILED_REQUESTS and not progress.cancel.is_set():
            try:
                bundle_id, spans, chunks = requests.popleft()
            except IndexError:
                return
            try:
                for attempt in range(1, ATTEMPTS + 1):
                    try:
                        blocks = _fetch(bundle_id, spans, chunks, progress)
                        break
                    except Cancelled:
                        raise
                    except Exception as error:
                        blocks = None
                        if attempt == ATTEMPTS or len(failed) >= MAX_FAILED_REQUESTS:
                            failed.append(error)
                            if len(failed) <= MAX_FAILED_REQUESTS:
                                print(f'mandown: Error: Bundle {bundle_id:016X}: {error}')
                            break
                        elif progress.cancel.wait(attempt):
                            raise Cancelled
                if blocks is None:
                    continue
                for chunk, block in zip(chunks, blocks):
                    with writer.lock:
                        for output, offset in chunk[4]:
                            writer.write(output, offset, block)
            except Cancelled:
                return
            except Exception as error:    # writing failed: stop everything
                fatal.append(error)

    try:
        for output in outputs:    # nothing to fetch: only finish them
            if not output.pending:
                writer.finish(output)
        _run_threads(min(CONNECTIONS, len(requests)), work)
    finally:
        writer.close()
        if unverifiable:
            _write_json(records_file, records)
    if fatal:
        raise fatal[0]
    if progress.cancel.is_set():
        raise Cancelled
    if writer.finished < len(outputs):
        print(f'mandown: Error: {len(outputs) - writer.finished} files are not complete. '
              'Download them again to continue where this stopped.')
        return False
    seconds = time.perf_counter() - started
    print(f'mandown: Finish: {len(items)} files are up to date '
          f'({human_size(total)} downloaded in {seconds:.1f}s).')
    return True
