# The HTTP client is imported inside the sync worker, so importing hash_helper
# never loads the network and TLS libraries.
import os, os.path, json, hashlib, threading, sys
from time import time
from itertools import compress
from operator import itemgetter
from . import hash_github, lepath, pyRitoFile, setting


class _SyncFuture:
    """Small event-backed result holder for the parallel hash-snapshot downloads.

    This path needs only set_result/set_exception/result/exception. Importing
    concurrent.futures here pulls in a much larger standard-library tree on
    Python 3.14 (including zipfile's optional Zstandard support) before the
    first GUI window is shown.
    """
    __slots__ = ('_done', '_result', '_exception')

    def __init__(self):
        self._done = threading.Event()
        self._result = None
        self._exception = None

    def set_result(self, result):
        self._result = result
        self._done.set()

    def set_exception(self, exception):
        self._exception = exception
        self._done.set()

    def result(self, timeout=None):
        if not self._done.wait(timeout):
            raise TimeoutError('Hash download did not finish in time.')
        if self._exception is not None:
            raise self._exception
        return self._result

    def exception(self, timeout=None):
        if not self._done.wait(timeout):
            raise TimeoutError('Hash download did not finish in time.')
        return self._exception

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HASH_ROOT = os.path.join(ROOT_DIR, 'pref', 'hashes')

# Hash tables rarely change; avoid six network requests on every GUI launch.
CDTB_SYNC_INTERVAL_SECONDS = 6 * 60 * 60
_HASH_INIT_LOCK = threading.Lock()

# The GUI waits a moment for this, so the line is there when the window opens.
on_first_report = None

def _startup_log(message):
    """Write a hash-sync message when the application's log is available."""
    stream = getattr(sys, 'stdout', None)
    if stream is None:
        return
    try:
        stream.write(f'{message}\n')
        stream.flush()
    except Exception:
        pass
    if on_first_report is not None:
        on_first_report()


class _SyncLog:
    """Console output of one hash sync: a start line once data arrives, the
    running total every few seconds, and nothing per file or per chunk."""
    INTERVAL_SECONDS = 5

    def __init__(self, total_files):
        self.total_files = total_files
        self.files_done = 0
        self.bytes = 0
        self.started = time()
        self._lock = threading.Lock()
        self._finished = threading.Event()
        self._reporter = None
        self._fallback_reported = False

    def add(self, size):
        with self._lock:
            self.bytes += size
            if self._reporter is None:
                _startup_log('hash_helper: Downloading hashes.')
                self._reporter = threading.Thread(target=self._report, daemon=True)
                self._reporter.start()

    def _report(self):
        while not self._finished.wait(self.INTERVAL_SECONDS):
            if self.bytes < 64 * 1024:    # only keep-alive messages so far
                _startup_log('hash_helper: Downloading: waiting for the server.')
                continue
            _startup_log(
                f'hash_helper: Downloading: {to_human(self.bytes)} so far, '
                f'{self.files_done} of {self.total_files} files done.'
            )

    def file_done(self):
        with self._lock:
            self.files_done += 1

    def fallback(self, error):
        with self._lock:
            if self._fallback_reported:
                return
            self._fallback_reported = True
        reason = error if isinstance(error, RuntimeError) else type(error).__name__
        _startup_log(
            f'hash_helper: GitHub download failed ({reason}); '
            f'using raw.communitydragon.org instead.'
        )

    def stop(self):
        self._finished.set()
        if self._reporter is not None:
            self._reporter.join()


def get_hash_separator(filename):
    # space separator in hashes txt
    # use this to skip using split()
    return 16 if filename in WAD_HASHES else 8


def _unique_wad_payloads(chunks):
    """Drop repeated candidate records that point to the same WAD payload.

    WAD duplicate chunks reuse the original file offset and compressed payload.
    Hash extraction depends on asset bytes, not the chunk's path/hash, so an
    identical payload only needs to be inspected once. Keep the extension in
    the identity because known path extensions determine which parser is used.
    """
    seen = set()
    unique = []
    duplicates = 0
    for chunk in chunks:
        identity = (
            chunk.offset,
            chunk.compressed_size,
            chunk.decompressed_size,
            chunk.compression_type,
            chunk.extension,
        )
        if identity in seen:
            duplicates += 1
            continue
        seen.add(identity)
        unique.append(chunk)
    return unique, duplicates


def _files_equal(first_path, second_path, chunk_size=1024**2):
    """Compare file contents without filecmp's process-wide stat cache."""
    try:
        if os.path.getsize(first_path) != os.path.getsize(second_path):
            return False

        with open(first_path, 'rb') as first, open(second_path, 'rb') as second:
            while True:
                first_chunk = first.read(chunk_size)
                second_chunk = second.read(chunk_size)
                if first_chunk != second_chunk:
                    return False
                if not first_chunk:
                    return True
    except OSError:
        return False


def _extract_worker_count(batch_count):
    """Use a small worker budget and leave CPU capacity for the GUI."""
    if batch_count <= 0:
        return 0
    logical_cpus = os.cpu_count() or 2
    reserved_budget = max(1, logical_cpus // 2)
    return max(1, min(3, reserved_budget, batch_count))


PROCESS_MIN_BYTES = 12 * 1024 * 1024  # below this, spawning workers costs more than it saves


def _process_worker_count(batch_count):
    """Worker processes for CPU-bound extraction (0/1 means: stay in-process).

    Extraction is pure-Python work, so threads cannot run it in parallel under
    the GIL (and contention can make it slower than a single thread). Leave a
    core free for the GUI.
    """
    if batch_count < 2:
        return 1
    return max(1, min(4, (os.cpu_count() or 2) - 1, batch_count))


def _run_ordered_in_processes(workers, batch_count, submit, merge, inline):
    """Run batches in a process pool, merging results strictly in input order.

    submit(pool, index) -> future; merge(index, result); inline(index) -> result
    computes a batch in this process. If the pool cannot start or a worker
    fails (spawn blocked, a worker crash, unpicklable data...), every batch that
    has not been merged yet is computed in-process instead, so the outcome is
    the same as a sequential run.
    """
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    next_merge = 0
    failed = False
    pool = None
    try:
        try:
            pool = ProcessPoolExecutor(
                max_workers=workers,
                mp_context=multiprocessing.get_context('spawn'),
            )
        except Exception:
            failed = True
        pending = {}
        next_submit = 0
        while not failed and next_merge < batch_count:
            try:
                while next_submit < batch_count and next_submit - next_merge < workers * 2:
                    pending[next_submit] = submit(pool, next_submit)
                    next_submit += 1
                result = pending.pop(next_merge).result()
            except Exception:
                failed = True
                break
            # Merge outside the try: a bug here must not be retried silently.
            merge(next_merge, result)
            next_merge += 1
    finally:
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
    if failed:
        _startup_log('hash_helper: Parallel extraction unavailable, continuing in this process.')
    for index in range(next_merge, batch_count):
        merge(index, inline(index))


def _merge_ordered_batch_results(completed_batches, next_batch_index, merge):
    """Merge only contiguous completed batches, preserving input order."""
    while next_batch_index in completed_batches:
        merge(completed_batches.pop(next_batch_index))
        next_batch_index += 1
    return next_batch_index


def to_human(size): return str(size >> ((max(size.bit_length()-1, 0)//10)*10)) + \
    ["", " KB", " MB", " GB", " TB", " PB",
        " EB"][max(size.bit_length()-1, 0)//10]

class Bin_Hashes(dict):
    def __getitem__(self, key):
        if key in self.keys():
            return super().__getitem__(key)
        else:
            super().__setitem__(key, pyRitoFile.bin.BINHasher.raw_to_hex(key))
            return super().__getitem__(key)


BIN_HASHES = (
    'hashes.binentries.txt',
    'hashes.binhashes.txt',
    'hashes.bintypes.txt',
    'hashes.binfields.txt'
)
WAD_HASHES = (
    'hashes.game.txt',
    'hashes.lcu.txt',
)
ALL_HASHES = BIN_HASHES + WAD_HASHES

class Storage:
    hashtables = {key: {} for key in ALL_HASHES}
    # Separate cache for user-authored entries. hashtables remains the merged
    # lookup view used by the rest of LtMAO.
    custom_hashtables = {}
    _loaded_signatures = {}
    _mask_viewer_hash_signature = None
    _mask_viewer_hash_cache = {}
    _mask_viewer_hash_missing = set()
    bin_hashes = Bin_Hashes()

    def read_all_hashes(): CustomHashes.read_all_hashes()
    def read_wad_hashes(): CustomHashes.read_wad_hashes()
    def read_bin_hashes(): CustomHashes.read_bin_hashes()
    def read_hashes_for_bin(obj): return CustomHashes.read_hashes_for_bin(obj)
    def read_hashes_for_wad(obj): return CustomHashes.read_hashes_for_wad(obj)
    def read_mask_viewer_hashes(keys): return CustomHashes.read_mask_viewer_hashes(keys)
    def free_all_hashes(): CustomHashes.free_all_hashes()
    def free_wad_hashes(): CustomHashes.free_wad_hashes()
    def free_bin_hashes(): CustomHashes.free_bin_hashes()


class CDTBHashes:
    # for syncing CDTB hashes
    local_dir = os.path.join(HASH_ROOT, 'cdtb_hashes')

    def local_file(filename):
        return f'{CDTBHashes.local_dir}/{filename}'

    def remote_file(filename):
        # return f'https://raw.githubusercontent.com/CommunityDragon/CDTB/master/cdragontoolbox/{filename}'
        return f'https://raw.communitydragon.org/data/hashes/lol/{filename}'
    
    def calculate_size():
        total_size = 0
        for root, dirs, files in os.walk(CDTBHashes.local_dir):
            for file in files:
                total_size += os.path.getsize(lepath.join(root, file))
        return to_human(total_size)

    @staticmethod
    def local_txt_signatures():
        """Return cheap metadata signatures for every local CDTB text table."""
        signatures = []
        for root, dirs, files in os.walk(CDTBHashes.local_dir):
            dirs.sort()
            for filename in files:
                if not filename.lower().endswith('.txt'):
                    continue
                path = lepath.join(root, filename)
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                relative_path = os.path.relpath(
                    path, CDTBHashes.local_dir
                ).replace(os.sep, '/')
                signatures.append([
                    relative_path,
                    stat.st_size,
                    getattr(stat, 'st_mtime_ns', int(stat.st_mtime * 1_000_000_000)),
                    getattr(stat, 'st_ctime_ns', int(stat.st_ctime * 1_000_000_000)),
                ])
        signatures.sort(key=lambda item: item[0])
        return signatures

    etag_path = f'{local_dir}/etag.json'
    sync_marker_path = f'{local_dir}/.sync-complete'
    ETAG = {}
    _sync_lock = threading.Lock()

    GITHUB_DOWNLOADS = 8    # at the same time

    @staticmethod
    def sync_hashes(*filenames, changed_files=None):
        sync_success = {}
        sync_success_lock = threading.Lock()
        updated = []
        errors = []
        _startup_log('hash_helper: Start: Checking for new hashes.')
        log = _SyncLog(len(filenames))
        download_slots = threading.Semaphore(CDTBHashes.GITHUB_DOWNLOADS)
        thread_local = threading.local()

        def get_session():
            # One per thread, so connections are reused safely.
            if not hasattr(thread_local, 'session'):
                from . import http_client
                thread_local.session = http_client.Session()
            return thread_local.session

        def submit(function):
            # Daemon threads, so a download never keeps LtMAO open after closing.
            future = _SyncFuture()

            def run():
                with download_slots:
                    try:
                        future.set_result(function())
                    except BaseException as error:
                        future.set_exception(error)

            threading.Thread(target=run, daemon=True).start()
            return future

        # What GitHub has now (see hash_github); None if it cannot be reached.
        snapshot = None
        try:
            snapshot = hash_github.Snapshot(
                get_session(),
                {
                    filename: (CDTBHashes.local_file(filename), CDTBHashes.ETAG.get(filename))
                    for filename in filenames
                },
                log,
            )
        except Exception as e:
            log.fallback(e)

        def sync_hash(filename):
            try:
                local_file = CDTBHashes.local_file(filename)
                if snapshot is not None:
                    try:
                        file_changed, record = snapshot.update(filename, submit, get_session)
                        with sync_success_lock:
                            sync_success[filename] = True
                            CDTBHashes.ETAG[filename] = record
                            if file_changed:
                                updated.append(filename)
                        log.file_done()
                        return
                    except Exception as e:
                        log.fallback(e)

                from . import http_client
                remote_file = CDTBHashes.remote_file(filename)
                etag_local = CDTBHashes.ETAG.get(filename)
                if etag_local and etag_local.startswith(('git:', 'github:')):
                    etag_local = None
                local_exists = os.path.isfile(local_file)
                file_changed = False

                # A conditional request lets the server return a tiny 304
                # response for unchanged tables instead of preparing a body.
                headers = {}
                if etag_local and local_exists:
                    headers['If-None-Match'] = etag_local

                with http_client.get(
                    remote_file,
                    headers=headers,
                    stream=True,
                    timeout=(10, 60),
                ) as response:
                    if response.status_code == 304:
                        if local_exists:
                            with sync_success_lock:
                                sync_success[filename] = True
                            log.file_done()
                            return
                        raise RuntimeError(
                            f'Received HTTP 304 without a local hash table: {filename}'
                        )

                    response.raise_for_status()
                    if response.status_code != 200:
                        raise RuntimeError(
                            f'Unexpected HTTP status {response.status_code} for {filename}'
                        )
                    etag_remote = response.headers.get('ETag')
                    if etag_remote is None:
                        # Drop stale validators even if the body transfer fails;
                        # the next retry must be unconditional as well.
                        CDTBHashes.ETAG.pop(filename, None)
                    needs_download = (
                        not local_exists
                        or etag_remote is None
                        or etag_local != etag_remote
                    )

                    if needs_download:
                        # Download atomically; preserve the previous table on failure.
                        os.makedirs(os.path.dirname(local_file), exist_ok=True)
                        temp_file = local_file + '.download.tmp'
                        try:
                            log.add(0)
                            with open(temp_file, 'wb') as output:
                                for chunk in response.iter_content(256 * 1024):
                                    output.write(chunk)
                                    log.add(len(chunk))
                            same_content = (
                                local_exists and _files_equal(temp_file, local_file)
                            )

                            if same_content:
                                os.remove(temp_file)
                            else:
                                os.replace(temp_file, local_file)
                                file_changed = True
                        except Exception:
                            try:
                                os.remove(temp_file)
                            except OSError:
                                pass
                            raise

                    if etag_remote is not None:
                        CDTBHashes.ETAG[filename] = etag_remote

                with sync_success_lock:
                    sync_success[filename] = True
                    if file_changed:
                        updated.append(filename)
                log.file_done()
            except Exception as e:
                with sync_success_lock:
                    sync_success[filename] = False
                    errors.append(e)
            
        threads = [
            threading.Thread(
                target = lambda f=filename: sync_hash(f),
                daemon = True
            )
            for filename in filenames
        ]                   
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if snapshot is not None:
            snapshot.close()
        log.stop()

        if changed_files is not None:
            changed_files.extend(updated)
        failed = sum(not sync_success.get(filename, False) for filename in filenames)
        if failed:
            # One line, not one per file: they usually share a cause.
            reason = errors[0] if errors else 'unknown error'
            if not isinstance(reason, (RuntimeError, OSError)) or hasattr(reason, 'request'):
                reason = type(reason).__name__
            _startup_log(
                f'hash_helper: Error: {failed} of {len(filenames)} hash files could '
                f'not be downloaded ({reason}); will try again next launch.'
            )
        elif updated:
            _startup_log(
                f'hash_helper: Finish: Updated {len(updated)} of {len(filenames)} hash files '
                f'({to_human(log.bytes)} in {time() - log.started:.0f}s).'
            )
        else:
            _startup_log('hash_helper: Finish: Hashes are up to date.')
        return not failed

    @staticmethod
    def sync_all(force=False, report_up_to_date=False):
        with CDTBHashes._sync_lock:
            local_files_exist = all(
                os.path.isfile(CDTBHashes.local_file(filename))
                for filename in ALL_HASHES
            )

            # The cache marker stores a fingerprint of etag.json. This means
            # manual edits (including renaming/removing an ETag entry) invalidate
            # the six-hour shortcut and force a fresh check against CommunityDragon.
            etag_data = {}
            etag_fingerprint = None
            try:
                with open(CDTBHashes.etag_path, 'rb') as etag_file:
                    etag_bytes = etag_file.read()
                loaded_etags = json.loads(etag_bytes.decode('utf-8'))
                if isinstance(loaded_etags, dict):
                    # Only accept validators for the six known tables and only
                    # as non-empty strings; malformed values must not become
                    # invalid HTTP header values.
                    etag_data = {
                        filename: etag
                        for filename, etag in loaded_etags.items()
                        if filename in ALL_HASHES
                        and isinstance(etag, str)
                        and etag
                        and etag.isascii()
                        and '\\r' not in etag
                        and '\\n' not in etag
                    }
                    if etag_data == loaded_etags:
                        etag_fingerprint = hashlib.sha256(etag_bytes).hexdigest()
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass

            marker_timestamp = 0
            marker_fingerprint = None
            marker_txt_files = None
            try:
                with open(CDTBHashes.sync_marker_path, 'r', encoding='utf-8') as marker:
                    marker_data = json.load(marker)
                if isinstance(marker_data, dict):
                    marker_timestamp = float(marker_data.get('synced_at', 0))
                    marker_fingerprint = marker_data.get('etag_sha256')
                    marker_txt_files = marker_data.get('txt_files')
            except (OSError, ValueError, TypeError):
                pass

            current_txt_files = CDTBHashes.local_txt_signatures()
            txt_cache_matches = marker_txt_files == current_txt_files
            etag_cache_matches = (
                etag_fingerprint is not None
                and marker_fingerprint == etag_fingerprint
            )

            # When a known local table changes, clear only its validator. That
            # makes its next request unconditional, restoring the server copy
            # instead of accepting a 304 for a locally edited file.
            modified_tables = []
            if isinstance(marker_txt_files, list):
                previous_signatures = {
                    item[0]: item[1:]
                    for item in marker_txt_files
                    if isinstance(item, list) and len(item) == 4
                }
                current_signatures = {
                    item[0]: item[1:]
                    for item in current_txt_files
                }
                for filename in ALL_HASHES:
                    if previous_signatures.get(filename) != current_signatures.get(filename):
                        modified_tables.append(filename)
            else:
                # Older releases stored only a timestamp in .sync-complete and
                # had no record of local table metadata. We cannot distinguish
                # untouched files from edits made before this upgrade, so force
                # one unconditional refresh of the six authoritative CDTB tables.
                modified_tables = list(ALL_HASHES)

            if (
                not force
                and local_files_exist
                and marker_timestamp
                and etag_cache_matches
                and txt_cache_matches
                and time() - marker_timestamp < CDTB_SYNC_INTERVAL_SECONDS
            ):
                age = max(0, int(time() - marker_timestamp))
                _startup_log(
                    f'hash_helper: Finish: Hashes are up to date (checked '
                    f'{age // 3600}h {(age % 3600) // 60}m ago).'
                )
                return True

            CDTBHashes.ETAG = etag_data
            for filename in modified_tables:
                CDTBHashes.ETAG.pop(filename, None)
            # Only worth mentioning for files that a previous sync had written.
            if isinstance(marker_txt_files, list) and modified_tables:
                _startup_log(
                    f'hash_helper: Local hash files changed, checking them again: '
                    f'{", ".join(modified_tables)}'
                )

            sync_succeeded = CDTBHashes.sync_hashes(*ALL_HASHES)

            # Save validators atomically, including any learned from successful
            # requests when another table failed.
            etag_bytes = json.dumps(
                CDTBHashes.ETAG,
                indent=4,
                ensure_ascii=False,
            ).encode('utf-8')
            os.makedirs(os.path.dirname(CDTBHashes.etag_path), exist_ok=True)
            temporary_etag = CDTBHashes.etag_path + '.tmp'
            with open(temporary_etag, 'wb') as etag_file:
                etag_file.write(etag_bytes)
            os.replace(temporary_etag, CDTBHashes.etag_path)

            # Persist the latest validators and local-file snapshot after every
            # attempt. A failed or partial sync receives timestamp zero, which
            # prevents an older successful marker from suppressing the retry.
            marker_data = {
                'synced_at': time() if sync_succeeded else 0,
                'etag_sha256': hashlib.sha256(etag_bytes).hexdigest(),
                'txt_files': CDTBHashes.local_txt_signatures(),
            }
            marker_bytes = json.dumps(
                marker_data,
                separators=(',', ':'),
            ).encode('ascii')
            os.makedirs(os.path.dirname(CDTBHashes.sync_marker_path), exist_ok=True)
            temporary_marker = CDTBHashes.sync_marker_path + '.tmp'
            with open(temporary_marker, 'wb') as marker:
                marker.write(marker_bytes)
            os.replace(temporary_marker, CDTBHashes.sync_marker_path)

            return sync_succeeded

class ExtractedHashes:
    # extracted hash
    local_dir = os.path.join(HASH_ROOT, 'extracted_hashes')

    def local_file(filename): 
        return f'{ExtractedHashes.local_dir}/{filename}'

    @staticmethod
    def calculate_size():
        total_size = 0
        for root, dirs, files in os.walk(ExtractedHashes.local_dir):
            for file in files:
                total_size += os.path.getsize(lepath.join(root, file))
        return to_human(total_size)
    
    @staticmethod
    def clear_extract_hashes(*filenames):
        for filename in filenames:
            eh_file = ExtractedHashes.local_file(filename)
            if os.path.exists(eh_file):
                os.remove(lepath.abs(eh_file))
        print('hash_helper: Finish: Clear Extract Hashes.')
    
    @staticmethod
    def extract(*file_paths):
        wad_unknown_count = 0
        wad_asset_count = 0
        wad_bin_count = 0
        wad_skn_count = 0
        wad_skl_count = 0
        wad_decompressed_bytes = 0
        wad_count = 0
        wad_candidate_count = 0
        wad_duplicate_count = 0
        full_read_count = 0
        raw_scan_fallback_count = 0
        wad_errors = []

        start_game_path = (
            'assets/',
            'clientstates/',
            'data/',
            'levels/',
            'maps/',
            'uiautoatlas/',
            'ux/'
        )

        def new_tables():
            return {
                'hashes.binentries.txt': {},
                'hashes.binhashes.txt': {},
                'hashes.game.txt': {}
            }

        hashtables = new_tables()

        # Hash extraction has a low-allocation BIN walker. Unsupported or
        # ambiguous layouts automatically fall back to the full BIN reader.
        from .pyRitoFile.bin_hash_extract import extract_bin_tables, read_mesh_names

        # Resolve BIN type/field hashes once, before worker threads start.
        # Bin_Hashes lazily caches missing names, so preloading also avoids
        # concurrent writes to that cache during parallel WAD processing.
        bin_hashes = {
            'VfxSystemDefinitionData': Storage.bin_hashes['VfxSystemDefinitionData'],
            'particlePath': Storage.bin_hashes['particlePath'],
            'StaticMaterialDef': Storage.bin_hashes['StaticMaterialDef'],
            'name': Storage.bin_hashes['name']
        }

        def extract_mesh(extension, path, raw=False, target=None):
            target = hashtables if target is None else target
            try:
                target['hashes.binhashes.txt'].update(
                    read_mesh_names(path, extension, raw)
                )
            except Exception:
                # A malformed or unsupported asset should not stop the rest
                # of a large WAD from being scanned.
                pass

        def extract_bin(path, raw=False):
            nonlocal full_read_count, raw_scan_fallback_count
            try:
                if raw:
                    data = path
                else:
                    with open(path, 'rb') as source:
                        data = source.read()
            except Exception:
                return

            tables, full_read, recovery_scan = extract_bin_tables(
                data, bin_hashes, start_game_path
            )
            merge(tables)
            full_read_count += full_read
            raw_scan_fallback_count += recovery_scan

        def wad_candidates(wad, names):
            """The chunks of one WAD that have to be looked into."""
            nonlocal wad_candidate_count, wad_duplicate_count

            # Use known WAD paths to avoid decompressing already identified
            # non-BIN assets (textures, audio, meshes, etc.). Unknown hashes
            # still need a lightweight content sniff to identify BIN/SKN/SKL.
            wad.un_hash(names)

            candidates = [
                chunk for chunk in wad.chunks
                if (
                    chunk.compression_type != pyRitoFile.wad.WADCompressionType.Satellite
                    and (
                        chunk.extension in ('bin', 'skn', 'skl')
                        or chunk.extension is None
                    )
                )
            ]
            wad_candidate_count += len(candidates)
            candidates, duplicates = _unique_wad_payloads(candidates)
            wad_duplicate_count += duplicates
            return candidates

        # The WAD being read in this process (one stream, reused).
        open_wad = [None, None]

        def wad_stream(path):
            if open_wad[0] != path:
                close_wad()
                open_wad[:] = path, pyRitoFile.stream.BytesStream.reader(path)
            return open_wad[1]

        def close_wad():
            if open_wad[1] is not None:
                try:
                    open_wad[1].close()
                except Exception:
                    pass
            open_wad[:] = None, None

        def process_chunks(path, chunks):
            nonlocal wad_unknown_count, wad_asset_count, wad_bin_count
            nonlocal wad_skn_count, wad_skl_count, wad_decompressed_bytes
            stream = wad_stream(path)
            for chunk in chunks:
                try:
                    if chunk.extension is None:
                        wad_unknown_count += 1
                        prefix = chunk.read_prefix(stream, size=8)
                        extension = pyRitoFile.wad.WADExtensioner.guess_asset_extension(prefix)
                        if extension not in ('bin', 'skn', 'skl'):
                            continue
                        chunk.extension = extension

                    if chunk.extension not in ('bin', 'skn', 'skl'):
                        continue

                    chunk.read_data(stream)
                    wad_decompressed_bytes += chunk.decompressed_size or 0
                    wad_asset_count += 1

                    if chunk.extension == 'bin':
                        wad_bin_count += 1
                        extract_bin(chunk.data, raw=True)
                    else:
                        if chunk.extension == 'skn':
                            wad_skn_count += 1
                        else:
                            wad_skl_count += 1
                        extract_mesh(chunk.extension, chunk.data, raw=True)
                except Exception:
                    # Continue with other assets if one chunk is unsupported.
                    pass
                finally:
                    chunk.free_data()

        def process_files(paths):
            for file_path in paths:
                extension = file_path.lower()[-3:]
                if extension == 'bin':
                    extract_bin(file_path)
                else:
                    extract_mesh(extension, file_path)

        def merge(tables):
            for filename, entries in tables.items():
                hashtables[filename].update(entries)

        def merge_records(index, records):
            """Take over what a worker process found for one unit of work."""
            nonlocal wad_unknown_count, wad_asset_count, wad_bin_count
            nonlocal wad_skn_count, wad_skl_count, wad_decompressed_bytes
            nonlocal full_read_count, raw_scan_fallback_count
            path, batch = units[index]
            for item, record in zip(batch, records):
                if record[0] == 'done':
                    merge(record[1])
                    full_read_count += record[2]
                    raw_scan_fallback_count += record[3]
                    if path is not None:
                        unknown, size, extension = record[4:]
                        wad_unknown_count += unknown
                        wad_asset_count += 1
                        wad_bin_count += extension == 'bin'
                        wad_skn_count += extension == 'skn'
                        wad_skl_count += extension == 'skl'
                        wad_decompressed_bytes += size
                elif record[0] == 'skip':
                    wad_unknown_count += record[1]
                elif path is not None:
                    process_chunks(path, [item])
                else:
                    process_files([item])
            report_progress(index)

        def report_progress(index):
            nonlocal last_report
            if time() - last_report >= 5:
                _startup_log(
                    f'hash_helper: Extracting: {(index + 1) * 100 // len(units)}% done.'
                )
                last_report = time()

        _startup_log('hash_helper: Start: Extract Hashes.')
        started = last_report = time()

        wad_paths = []
        direct_assets = []
        for file_path in file_paths:
            lower_path = file_path.lower()
            if lower_path.endswith('.wad.client'):
                wad_paths.append(file_path)
            elif lower_path.endswith(('.bin', '.skn', '.skl')):
                direct_assets.append(file_path)

        # Work is split into units (some chunks of one WAD, or some loose files)
        # that are shared by one set of worker processes. Results are merged in
        # input order, WADs first.
        units = []    # (WAD path or None, chunks or file paths)
        estimated_bytes = 0
        batch_size = 32
        wad_count = 0
        if wad_paths:
            valid_wad_paths = []
            wads = []
            for path in wad_paths:
                try:
                    wads.append(pyRitoFile.wad.WAD().read(path))
                    valid_wad_paths.append(path)
                except Exception as error:
                    wad_errors.append((path, error))

            # Keep only readable archives in the combined name lookup and
            # processing plan. Loose BIN/SKN/SKL inputs still proceed if one
            # selected WAD is damaged or inaccessible.
            wad_paths = valid_wad_paths
            wad_count = len(wads)
            if wads:
                names = Storage.read_hashes_for_wad(pyRitoFile.wad.WAD(
                    chunks=[chunk for wad in wads for chunk in wad.chunks]
                ))
                for path, wad in zip(wad_paths, wads):
                    try:
                        candidates = wad_candidates(wad, names)
                    except Exception as error:
                        wad_errors.append((path, error))
                        continue

                    units.extend(
                        (path, candidates[start:start + batch_size])
                        for start in range(0, len(candidates), batch_size)
                    )
                    # Unknown chunks are mostly only sniffed, and only the start of
                    # a mesh is parsed, so both count for little.
                    estimated_bytes += sum(
                        (chunk.decompressed_size or 0)
                        * {'bin': 1.0, None: 0.25}.get(chunk.extension, 0.05)
                        for chunk in candidates
                    )
                del names
            del wads
        units.extend(
            (None, direct_assets[start:start + batch_size])
            for start in range(0, len(direct_assets), batch_size)
        )

        # Worker processes are only worth their start-up time for a lot of work.
        workers = _process_worker_count(len(units))
        if workers >= 2 and estimated_bytes < PROCESS_MIN_BYTES:
            try:
                estimated_bytes += sum(
                    os.path.getsize(p) for p in direct_assets if p.lower().endswith('.bin')
                )
            except OSError:
                pass

        processes = 1
        try:
            if workers >= 2 and (
                estimated_bytes >= PROCESS_MIN_BYTES or len(direct_assets) >= 2000
            ):
                processes = workers
                from .pyRitoFile import bin_hash_extract as worker_module

                def submit(pool, index):
                    path, batch = units[index]
                    if path is None:
                        return pool.submit(
                            worker_module.scan_bin_file_batch,
                            batch, bin_hashes, start_game_path,
                        )
                    return pool.submit(
                        worker_module.scan_wad_chunk_batch,
                        path, batch, bin_hashes, start_game_path,
                    )

                _run_ordered_in_processes(
                    workers, len(units), submit, merge_records,
                    lambda index: [('defer',)] * len(units[index][1]),
                )
            else:
                # Pure-Python parsing: threads would only fight over the GIL, so
                # run the units one after another.
                for index, (path, batch) in enumerate(units):
                    if path is not None:
                        process_chunks(path, batch)
                    else:
                        process_files(batch)
                    report_progress(index)
        finally:
            close_wad()

        # Persist only newly discovered mappings. Keep older unique extracted
        # mappings, but do not duplicate anything already supplied by CDTB/custom.
        for filename, hashtable in hashtables.items():
            local_file = ExtractedHashes.local_file(filename)
            existing_extracted = CustomHashes._read_table(local_file, filename)
            # A fresh scan is authoritative for hashes it rediscovers. Keep
            # older extracted mappings only when this scan did not find them.
            hashtable = {**existing_extracted, **hashtable}

            # Only the keys that this scan found matter here, so avoid loading
            # the (very large) CDTB tables into dictionaries just to test them.
            wanted_hashes = set(hashtable)
            custom_keys = CustomHashes._read_keys(
                CustomHashes.local_file(filename), filename, wanted_hashes
            )
            if wad_paths and filename in WAD_HASHES:
                # A custom row for a key that is already extracted is a leftover,
                # removed the next time the WAD tables are loaded.
                custom_keys -= set(existing_extracted)
            blocked_hashes = custom_keys | CustomHashes._read_keys(
                CDTBHashes.local_file(filename), filename, wanted_hashes
            )
            hashtable = {
                key: value for key, value in hashtable.items()
                if key and value and key not in blocked_hashes
            }

            # Avoid sorting and rewriting large extracted tables when a
            # repeated scan discovers no new mappings and no source priority
            # changes require cleanup.
            if hashtable != existing_extracted:
                if hashtable:
                    # Match CDTB ordering: alphabetically by mapped WAD path.
                    # Reuse the common atomic writer for consistent formatting.
                    CustomHashes._write_table(local_file, hashtable)
                elif os.path.exists(local_file):
                    os.remove(local_file)

            Storage._loaded_signatures.pop(filename, None)

        for path, error in wad_errors:
            print(f'hash_helper: Error: Could not process WAD: {path}: {error}')

        print(
            f'hash_helper: Finish: Extract: {len(file_paths)} input(s), '
            f'{wad_count} WAD(s), {wad_candidate_count} candidate WAD chunks, '
            f'{wad_duplicate_count} duplicate payloads skipped, '
            f'{len(direct_assets)} direct assets, '
            f'{full_read_count} BINs read in full '
            f'({raw_scan_fallback_count} with recovery), {processes} process(es); '
            f'{wad_asset_count} assets: {wad_bin_count} BIN, {wad_skn_count} SKN, '
            f'{wad_skl_count} SKL, {wad_unknown_count} unknown candidates, '
            f'{wad_decompressed_bytes / (1024 * 1024):.1f} MiB, '
            f'in {time() - started:.1f}s.'
        )
        return len(wad_errors)

class CustomHashes:
    # User-maintained mappings only; runtime lookup layers all three stores.
    local_dir = os.path.join(HASH_ROOT, 'custom_hashes')

    def local_file(filename): 
        return f'{CustomHashes.local_dir}/{filename}'
    
    def calculate_size():
        total_size = 0
        for root, dirs, files in os.walk(CustomHashes.local_dir):
            for file in files:
                total_size += os.path.getsize(lepath.join(root, file))
        return to_human(total_size)

    @staticmethod
    def _read_table(path, filename):
        table = {}
        if not os.path.isfile(path):
            return table
        sep = get_hash_separator(filename)
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.rstrip('\r\n')
                if len(line) <= sep:
                    continue
                key, value = line[:sep], line[sep + 1:]
                if key and value:
                    table[key] = value
        return table

    @staticmethod
    def _read_matching_table(path, filename, wanted):
        """Read only requested hash rows without building the full table."""
        if not wanted or not os.path.isfile(path):
            return {}

        separator = get_hash_separator(filename)
        wanted_bytes = {key.encode('utf-8') for key in wanted}
        key_of = itemgetter(slice(0, separator))
        table = {}
        with open(path, 'rb') as source:
            while lines := source.readlines(1 << 16):
                # Picks out the wanted rows without running Python code for the
                # millions of other ones.
                for line in compress(lines, map(wanted_bytes.__contains__, map(key_of, lines))):
                    value = line[separator + 1:].rstrip(b'\r\n')
                    if value:
                        table[line[:separator].decode('utf-8', errors='replace')] = value.decode(
                            'utf-8', errors='replace'
                        )
        return table

    @staticmethod
    def read_mask_viewer_hashes(mask_hashes):
        """Resolve Mask Viewer column names using hashes.binhashes.txt only.

        Cache hits and misses while the three source files remain unchanged.
        Source priority matches the normal hash layering:
        extracted, then CDTB, then custom.
        """
        filename = 'hashes.binhashes.txt'
        wanted = {
            value for value in mask_hashes
            if isinstance(value, str) and len(value) == 8
        }
        if not wanted:
            return {}

        paths = (
            lepath.join(ExtractedHashes.local_dir, filename),
            lepath.join(CDTBHashes.local_dir, filename),
            lepath.join(CustomHashes.local_dir, filename),
        )
        signature = (paths, CustomHashes._file_signature(paths))
        if Storage._mask_viewer_hash_signature != signature:
            Storage._mask_viewer_hash_signature = signature
            Storage._mask_viewer_hash_cache = {}
            Storage._mask_viewer_hash_missing = set()

        cache = Storage._mask_viewer_hash_cache
        missing = Storage._mask_viewer_hash_missing
        remaining = wanted.difference(cache).difference(missing)

        # This deliberately opens no other hash table, and stops checking
        # lower-priority sources as soon as every requested key is found.
        for path in paths:
            if not remaining:
                break
            found = CustomHashes._read_matching_table(
                path, filename, remaining
            )
            cache.update(found)
            remaining.difference_update(found)

        missing.update(remaining)
        return {key: cache[key] for key in wanted if key in cache}

    @staticmethod
    def _collect_bin_hashes(value, hashes32, hashes64, seen):
        """Collect hash-shaped strings from the parsed BIN object tree."""
        if isinstance(value, str):
            if len(value) not in (8, 16):
                return
            try:
                int(value, 16)
            except ValueError:
                return
            (hashes32 if len(value) == 8 else hashes64).add(value)
            return

        if value is None or isinstance(
            value, (int, float, bool, bytes, bytearray, memoryview)
        ):
            return

        identity = id(value)
        if identity in seen:
            return
        seen.add(identity)

        if isinstance(value, dict):
            for key, item in value.items():
                CustomHashes._collect_bin_hashes(key, hashes32, hashes64, seen)
                CustomHashes._collect_bin_hashes(item, hashes32, hashes64, seen)
            return

        if isinstance(value, (list, tuple, set, frozenset)):
            for item in value:
                CustomHashes._collect_bin_hashes(
                    item, hashes32, hashes64, seen
                )
            return

        slots = getattr(type(value), '__slots__', ())
        if isinstance(slots, str):
            slots = (slots,)
        for name in slots:
            try:
                item = getattr(value, name)
            except AttributeError:
                continue
            CustomHashes._collect_bin_hashes(
                item, hashes32, hashes64, seen
            )

    @staticmethod
    def read_hashes_for_bin(obj):
        """Load only hash mappings referenced by one parsed BIN.

        Lookup order mirrors BINHasher.hex_to_raw: binfields, bintypes,
        binhashes, binentries for 32-bit values, then lcu and game for
        64-bit values. Within each table, extracted mappings take
        precedence over CDTB, which takes precedence over custom mappings.
        """
        hashes32 = set()
        hashes64 = set()
        CustomHashes._collect_bin_hashes(
            obj, hashes32, hashes64, set()
        )
        return CustomHashes.read_matching_bin_hashes(hashes32, hashes64)

    @staticmethod
    def read_matching_bin_hashes(hashes32, hashes64):
        """Load the BIN (8-digit) and WAD (16-digit) names of known hashes."""
        hashtables = {filename: {} for filename in ALL_HASHES}
        source_dirs = (
            ExtractedHashes.local_dir,
            CDTBHashes.local_dir,
            CustomHashes.local_dir,
        )

        for filenames, wanted in ((BIN_HASHES, hashes32), (WAD_HASHES, hashes64)):
            remaining = set(wanted)
            for filename in reversed(filenames):
                table = {}
                for directory in source_dirs:
                    if not remaining:
                        break
                    found = CustomHashes._read_matching_table(
                        lepath.join(directory, filename), filename, remaining
                    )
                    table.update(found)
                    remaining.difference_update(found)
                hashtables[filename] = table

        return hashtables

    @staticmethod
    def read_hashes_for_wad(obj):
        """Load only game/LCU mappings referenced by this WAD's chunk TOC.

        Preserve the existing WAD lookup order (LCU before game) and the
        extracted/CDTB/custom source precedence without building dictionaries
        for unrelated archive paths.
        """
        wanted = {
            chunk.hash for chunk in obj.chunks
            if isinstance(chunk.hash, str)
            and len(chunk.hash) == 16
        }
        if not wanted:
            return {filename: {} for filename in ALL_HASHES}

        hashtables = {filename: {} for filename in ALL_HASHES}
        source_dirs = (
            ExtractedHashes.local_dir,
            CDTBHashes.local_dir,
            CustomHashes.local_dir,
        )

        for filename in reversed(WAD_HASHES):
            remaining = set(wanted)
            table = {}
            for directory in source_dirs:
                if not remaining:
                    break
                found = CustomHashes._read_matching_table(
                    lepath.join(directory, filename), filename, remaining
                )
                table.update(found)
                remaining.difference_update(found)
            hashtables[filename] = table

        return hashtables

    @staticmethod
    def _read_keys(path, filename, wanted):
        """Return the subset of `wanted` that _read_table(path) would contain."""
        return set(CustomHashes._read_matching_table(path, filename, wanted))

    @staticmethod
    def _write_table(path, table):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not table:
            if os.path.exists(path):
                os.remove(path)
            return
        temporary_file = path + '.tmp'
        with open(temporary_file, 'w', encoding='utf-8', newline='\n') as output:
            output.writelines(map(
                '%s %s\n'.__mod__,
                sorted(table.items(), key=itemgetter(1)),
            ))
        os.replace(temporary_file, path)

    @staticmethod
    def _migrate_custom_table(filename, cdtb_table, extracted_table):
        """Remove legacy rows already owned by CDTB or extracted hashes."""
        local_file = CustomHashes.local_file(filename)
        custom_table = CustomHashes._read_table(local_file, filename)
        blocked_hashes = set(cdtb_table) | set(extracted_table)
        polluted = {key for key in custom_table if key in blocked_hashes}
        if not polluted:
            return custom_table, 0

        # CDTB and extracted tables are authoritative for overlapping keys.
        # The duplicate custom rows are redundant, so clean them directly
        # without creating a separate backup file during normal operation.
        custom_table = {
            key: value for key, value in custom_table.items()
            if key not in blocked_hashes
        }
        CustomHashes._write_table(local_file, custom_table)
        return custom_table, len(polluted)

    @staticmethod
    def _file_signature(paths):
        signature_parts = []
        for path in paths:
            try:
                stat = os.stat(path)
                signature_parts.append((
                    stat.st_mtime_ns, stat.st_size, getattr(stat, 'st_ino', 0)
                ))
            except FileNotFoundError:
                signature_parts.append(None)
        return tuple(signature_parts)

    @staticmethod
    def read_hashes(*filenames):
        # CDTB and extracted mappings are authoritative. Legacy merged rows
        # are removed from custom_hashes before building the runtime lookup.
        sources = (CDTBHashes.local_dir, ExtractedHashes.local_dir, CustomHashes.local_dir)
        for filename in filenames:
            paths = [lepath.join(directory, filename) for directory in sources]
            signature = CustomHashes._file_signature(paths)
            if Storage._loaded_signatures.get(filename) == signature:
                continue

            cdtb_table = CustomHashes._read_table(paths[0], filename)
            extracted_table = CustomHashes._read_table(paths[1], filename)
            custom_table, _ = CustomHashes._migrate_custom_table(
                filename, cdtb_table, extracted_table
            )

            merged = {}
            merged.update(cdtb_table)
            merged.update(extracted_table)
            merged.update(custom_table)
            Storage.custom_hashtables[filename] = custom_table.copy()
            Storage.hashtables[filename] = merged
            Storage._loaded_signatures[filename] = CustomHashes._file_signature(paths)

    @staticmethod
    def read_custom_hashes(*filenames):
        # Load only the clean custom layer before adding/editing user mappings.
        for filename in filenames:
            cdtb_table = CustomHashes._read_table(
                CDTBHashes.local_file(filename), filename
            )
            extracted_table = CustomHashes._read_table(
                ExtractedHashes.local_file(filename), filename
            )
            custom_table, _ = CustomHashes._migrate_custom_table(
                filename, cdtb_table, extracted_table
            )
            # Keep the legacy editing view aliased to the custom cache so
            # callers that mutate Storage.hashtables after this read are saved
            # only into the custom store by write_hashes().
            Storage.custom_hashtables[filename] = custom_table
            Storage.hashtables[filename] = custom_table
            Storage._loaded_signatures.pop(filename, None)

    @staticmethod
    def add_hashes(filename, entries):
        """Add only unique user-owned hashes to the custom store."""
        os.makedirs(CustomHashes.local_dir, exist_ok=True)
        local_file = CustomHashes.local_file(filename)
        cdtb_table = CustomHashes._read_table(
            CDTBHashes.local_file(filename), filename
        )
        extracted_table = CustomHashes._read_table(
            ExtractedHashes.local_file(filename), filename
        )
        custom_table, removed_pollution = CustomHashes._migrate_custom_table(
            filename, cdtb_table, extracted_table
        )
        blocked_hashes = set(cdtb_table) | set(extracted_table)

        added = updated = skipped_known = skipped_custom = 0
        for key, value in entries:
            if not key or not value:
                continue
            if key in blocked_hashes:
                skipped_known += 1
                continue
            previous = custom_table.get(key)
            if previous is None:
                custom_table[key] = value
                added += 1
            elif previous == value:
                skipped_custom += 1
            else:
                custom_table[key] = value
                updated += 1

        CustomHashes._write_table(local_file, custom_table)

        Storage._loaded_signatures.pop(filename, None)
        Storage.custom_hashtables[filename] = custom_table.copy()
        Storage.hashtables[filename] = {}
        return {
            'added': added,
            'updated': updated,
            'skipped_known': skipped_known,
            'skipped_custom': skipped_custom,
            'removed_pollution': removed_pollution,
            'path': os.path.abspath(local_file),
            'exists': os.path.isfile(local_file),
            'stored': len(custom_table),
        }

    @staticmethod
    def write_hashes(*filenames):
        # Persist the explicitly cached custom layer, never the merged lookup.
        os.makedirs(CustomHashes.local_dir, exist_ok=True)
        for filename in filenames:
            local_file = CustomHashes.local_file(filename)
            cdtb_table = CustomHashes._read_table(
                CDTBHashes.local_file(filename), filename
            )
            extracted_table = CustomHashes._read_table(
                ExtractedHashes.local_file(filename), filename
            )
            custom_table = Storage.custom_hashtables.get(filename)
            if custom_table is None:
                # Preserve the legacy file before removing rows copied from
                # CDTB/extracted stores, even when this is the first API used.
                custom_table, _ = CustomHashes._migrate_custom_table(
                    filename, cdtb_table, extracted_table
                )
            else:
                custom_table = custom_table.copy()
            blocked_hashes = set(cdtb_table) | set(extracted_table)
            custom_table = {
                key: value for key, value in custom_table.items()
                if key not in blocked_hashes
            }
            CustomHashes._write_table(local_file, custom_table)
            Storage.custom_hashtables[filename] = custom_table.copy()
            Storage._loaded_signatures.pop(filename, None)

    @staticmethod
    def read_bin_hashes():
        CustomHashes.read_hashes(*BIN_HASHES)

    @staticmethod
    def read_wad_hashes():
        CustomHashes.read_hashes(*WAD_HASHES)

    @staticmethod
    def read_all_hashes():
        CustomHashes.read_hashes(*ALL_HASHES)

    @staticmethod
    def free_hashes(*filenames):
        for filename in filenames:
            Storage.hashtables[filename] = {}
            Storage.custom_hashtables.pop(filename, None)
            Storage._loaded_signatures.pop(filename, None)

    @staticmethod
    def free_bin_hashes(*filenames):
        CustomHashes.free_hashes(*BIN_HASHES)

    @staticmethod
    def free_wad_hashes(*filenames):
        CustomHashes.free_hashes(*WAD_HASHES)

    @staticmethod
    def free_all_hashes():
        CustomHashes.free_hashes(*ALL_HASHES)

    @staticmethod
    def combine_custom_hashes(*filenames):
        # Compatibility shim: stores stay separate; lookups are layered in memory.
        print('hash_helper: Combine skipped: hash stores remain separate.')

    @staticmethod
    def reset_custom_hashes(*filenames):
        # Reset only the user-authored layer. CDTB and extracted data are untouched.
        os.makedirs(CustomHashes.local_dir, exist_ok=True)
        for filename in filenames:
            path = CustomHashes.local_file(filename)
            if os.path.exists(path):
                os.remove(path)
            Storage._loaded_signatures.pop(filename, None)
            Storage.hashtables[filename] = {}
            Storage.custom_hashtables.pop(filename, None)
        print('hash_helper: Finish: Clear Custom Hashes.')


def init(create_dirs=True):
    # Resolve configured paths independently from creating their directories.
    # The first GUI page can therefore be built without touching pref/hashes;
    # the startup sync creates the directories after the window is visible.
    with _HASH_INIT_LOCK:
        def resolve_path(value):
            return value if os.path.isabs(value) else os.path.abspath(os.path.join(ROOT_DIR, value))

        CDTBHashes.local_dir = resolve_path(
            setting.get('CDTBHashes.local_dir', CDTBHashes.local_dir)
        )
        CDTBHashes.etag_path = lepath.join(CDTBHashes.local_dir, 'etag.json')
        CDTBHashes.sync_marker_path = lepath.join(
            CDTBHashes.local_dir, '.sync-complete'
        )
        ExtractedHashes.local_dir = resolve_path(
            setting.get('ExtractedHashes.local_dir', ExtractedHashes.local_dir)
        )
        CustomHashes.local_dir = resolve_path(
            setting.get('CustomHashes.local_dir', CustomHashes.local_dir)
        )

        if create_dirs:
            os.makedirs(CDTBHashes.local_dir, exist_ok=True)
            os.makedirs(ExtractedHashes.local_dir, exist_ok=True)
            os.makedirs(CustomHashes.local_dir, exist_ok=True)
