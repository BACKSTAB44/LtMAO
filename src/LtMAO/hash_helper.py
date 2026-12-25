# requests costs ~0.5 s to import on Windows. It is imported lazily inside the
# sync worker so importing hash_helper never delays the GUI.
import os, os.path, json, hashlib, threading, sys
from time import time
from operator import itemgetter
from concurrent.futures import Future, ThreadPoolExecutor, wait, FIRST_COMPLETED
from . import hash_github, lepath, pyRitoFile, setting

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HASH_ROOT = os.path.join(ROOT_DIR, 'pref', 'hashes')

# Hash tables rarely change; avoid six network requests on every GUI launch.
CDTB_SYNC_INTERVAL_SECONDS = 6 * 60 * 60
_HASH_INIT_LOCK = threading.Lock()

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
                import requests
                thread_local.session = requests.Session()
            return thread_local.session

        def submit(function):
            # Daemon threads, so a download never keeps LtMAO open after closing.
            future = Future()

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

                import requests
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

                with requests.get(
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
                    # invalid HTTP header values in requests.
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
        raw_scan_fallback_count = 0
        raw_scan_fallback_lock = threading.Lock()

        wad_hash = pyRitoFile.wad.WADHasher.normalized_path_to_hex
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
        try:
            from .pyRitoFile.bin_hash_extract import (
                extract_bin_hashes, extract_bin_entry_mapping,
            )
        except Exception:
            extract_bin_hashes = None
            extract_bin_entry_mapping = None

        # Resolve BIN type/field hashes once, before worker threads start.
        # Bin_Hashes lazily caches missing names, so preloading also avoids
        # concurrent writes to that cache during parallel WAD processing.
        bin_hashes = {
            'VfxSystemDefinitionData': Storage.bin_hashes['VfxSystemDefinitionData'],
            'particlePath': Storage.bin_hashes['particlePath'],
            'StaticMaterialDef': Storage.bin_hashes['StaticMaterialDef'],
            'name': Storage.bin_hashes['name']
        }

        def extract_skn(path, raw=False, target=None):
            target = hashtables if target is None else target
            try:
                skn = pyRitoFile.skn.SKN().read(path, raw)
                output = target['hashes.binhashes.txt']
                for submesh in skn.submeshes:
                    output[submesh.bin_hash] = submesh.name
            except Exception:
                # A malformed or unsupported asset should not stop the rest
                # of a large WAD from being scanned.
                pass

        def extract_skl(path, raw=False, target=None):
            target = hashtables if target is None else target
            try:
                skl = pyRitoFile.skl.SKL().read(path, raw)
                output = target['hashes.binhashes.txt']
                for joint in skl.joints:
                    output[joint.bin_hash] = joint.name
            except Exception:
                pass

        def extract_bin(path, raw=False, target=None):
            target = hashtables if target is None else target

            def extract_file_value(value, value_type):
                if value_type == pyRitoFile.bin.BINType.STRING:
                    if not isinstance(value, str):
                        return
                    value = value.lower()
                    if value.startswith(start_game_path):
                        game_hashes = target['hashes.game.txt']
                        game_hashes[wad_hash(value)] = value

                        # Texture scale variants are implicit WAD lookups.
                        if value.endswith('.dds'):
                            dirname, basename = value.rsplit('/', 1) if '/' in value else ('', value)
                            prefix = f'{dirname}/' if dirname else ''
                            value2x = f'{prefix}2x_{basename}'
                            value4x = f'{prefix}4x_{basename}'
                            game_hashes[wad_hash(value2x)] = value2x
                            game_hashes[wad_hash(value4x)] = value4x
                        # A BIN reference is useful to modders in both forms:
                        # the compiled .bin asset and its editable .py companion.
                        # Each hash is filtered independently against CDTB/custom.
                        if value.endswith('.bin'):
                            valuepy = lepath.ext(value, '.bin', '.py')
                            game_hashes[wad_hash(valuepy)] = valuepy
                elif value_type in (pyRitoFile.bin.BINType.LIST, pyRitoFile.bin.BINType.LIST2):
                    for item in value.data:
                        extract_file_value(item, value_type)
                elif value_type in (pyRitoFile.bin.BINType.EMBED, pyRitoFile.bin.BINType.POINTER):
                    if value.data is not None:
                        for nested_field in value.data:
                            extract_file_field(nested_field)

            def extract_file_field(field):
                if field.type in (pyRitoFile.bin.BINType.LIST, pyRitoFile.bin.BINType.LIST2):
                    for item in field.data:
                        extract_file_value(item, field.value_type)
                elif field.type in (pyRitoFile.bin.BINType.EMBED, pyRitoFile.bin.BINType.POINTER):
                    if field.data is not None:
                        for nested_field in field.data:
                            extract_file_field(nested_field)
                elif field.type == pyRitoFile.bin.BINType.MAP:
                    for key, value in field.data.items():
                        extract_file_value(key, field.key_type)
                        extract_file_value(value, field.value_type)
                elif field.type == pyRitoFile.bin.BINType.OPTION and field.value_type == pyRitoFile.bin.BINType.STRING:
                    if field.data is not None:
                        extract_file_value(field.data, field.value_type)
                else:
                    extract_file_value(field.data, field.type)

            # Read the BIN bytes once. The small record scan below can recover
            # top-level VFX/StaticMaterialDef names even if a complex object has
            # a hash-width ambiguity in the full object parser.
            try:
                if raw:
                    data = path
                else:
                    with open(path, 'rb') as source:
                        data = source.read()
            except Exception:
                return

            if extract_bin_hashes is not None:
                fast_result = extract_bin_hashes(
                    data,
                    bin_hashes=bin_hashes,
                    start_game_path=start_game_path,
                )
                if fast_result is not None:
                    for filename, entries in fast_result.items():
                        target[filename].update(entries)
                    return

            binentries = target['hashes.binentries.txt']

            def recover_raw_mappings():
                # This scan is intentionally a fallback. A successful full parse
                # already extracts BIN links and VFX/material entry names, so
                # scanning every BIN a second time only wastes CPU and memory.
                nonlocal raw_scan_fallback_count
                with raw_scan_fallback_lock:
                    raw_scan_fallback_count += 1

                def read_u16(offset):
                    if offset < 0 or offset + 2 > len(data):
                        return None
                    return int.from_bytes(data[offset:offset + 2], 'little')

                def read_u32(offset):
                    if offset < 0 or offset + 4 > len(data):
                        return None
                    return int.from_bytes(data[offset:offset + 4], 'little')

                # Extract links and top-level VFX/StaticMaterialDef names from
                # their raw records when the full parser cannot recover them.
                try:
                    offset = 16 if data[:4] == b'PTCH' else 4
                    if data[offset - 4:offset] != b'PROP':
                        raise ValueError('Not a PROP/PTCH BIN')
                    version = read_u32(offset)
                    offset += 4
                    if version not in (1, 2, 3):
                        raise ValueError('Unsupported BIN version')

                    if version >= 2:
                        link_count = read_u32(offset)
                        offset += 4
                        if link_count is None or link_count > (len(data) - offset) // 2:
                            raise ValueError('Invalid BIN link count')
                        for _ in range(link_count):
                            link_length = read_u16(offset)
                            offset += 2
                            if link_length is None or offset + link_length > len(data):
                                raise ValueError('Invalid BIN link')
                            try:
                                link = data[offset:offset + link_length].decode('utf-8')
                                extract_file_value(link, pyRitoFile.bin.BINType.STRING)
                            except Exception:
                                pass
                            offset += link_length

                    entry_count = read_u32(offset)
                    offset += 4
                    if entry_count is None or entry_count > (len(data) - offset) // 4:
                        raise ValueError('Invalid BIN entry count')
                    entry_types = [
                        read_u32(offset + index * 4)
                        for index in range(entry_count)
                    ]
                    offset += entry_count * 4

                    vfx_type = int(bin_hashes['VfxSystemDefinitionData'], 16)
                    static_material_type = int(bin_hashes['StaticMaterialDef'], 16)
                    for entry_type in entry_types:
                        object_size = read_u32(offset)
                        offset += 4
                        if object_size is None:
                            break
                        body_start = offset
                        body_end = body_start + object_size
                        if body_end > len(data) or object_size < 6:
                            break

                        if (
                            entry_type in (vfx_type, static_material_type)
                            and extract_bin_entry_mapping is not None
                        ):
                            recovered = extract_bin_entry_mapping(
                                data[body_start:body_end],
                                entry_type=entry_type,
                                bin_hashes=bin_hashes,
                            )
                            if recovered is not None:
                                entry_hash, value = recovered
                                if entry_type == vfx_type:
                                    binentries[entry_hash] = value
                                else:
                                    is_wide_hash = (
                                        pyRitoFile.bin.BINHasher.is_hash(value)
                                        and len(value) == 16
                                    )
                                    if not is_wide_hash:
                                        binentries[entry_hash] = value

                        offset = body_end
                except Exception:
                    # Keep every mapping recovered before the malformed region.
                    pass

            try:
                bin_file = pyRitoFile.bin.BIN().read(
                    data, True, skip_ambiguous_entries=True
                )
            except Exception:
                recover_raw_mappings()
                return

            # A single malformed field should not prevent extraction from
            # other entries in this BIN. The raw scanner is only needed if a
            # relevant top-level record was skipped or lacked its key field.
            needs_raw_recovery = False
            for entry in bin_file.entries or []:
                relevant_entry = entry.type in (
                    bin_hashes['VfxSystemDefinitionData'],
                    bin_hashes['StaticMaterialDef'],
                )
                mapping_found = False
                try:
                    if entry.type == bin_hashes['VfxSystemDefinitionData']:
                        for field in entry.data or []:
                            if field.hash == bin_hashes['particlePath']:
                                binentries[entry.hash] = field.data
                                mapping_found = (
                                    field.type == pyRitoFile.bin.BINType.STRING
                                    and isinstance(field.data, str)
                                )
                                break
                    elif entry.type == bin_hashes['StaticMaterialDef']:
                        for field in entry.data or []:
                            if field.hash == bin_hashes['name']:
                                material_name = field.data
                                is_wide_hash = (
                                    isinstance(material_name, str)
                                    and pyRitoFile.bin.BINHasher.is_hash(material_name)
                                    and len(material_name) == 16
                                )
                                if material_name is not None and not is_wide_hash:
                                    binentries[entry.hash] = material_name
                                mapping_found = (
                                    field.type == pyRitoFile.bin.BINType.STRING
                                    and isinstance(material_name, str)
                                )
                                break
                except Exception:
                    pass

                if relevant_entry and not mapping_found:
                    needs_raw_recovery = True

                for field in entry.data or []:
                    try:
                        extract_file_field(field)
                    except Exception:
                        pass

            for link in bin_file.links or []:
                try:
                    extract_file_value(link, pyRitoFile.bin.BINType.STRING)
                except Exception:
                    pass

            if needs_raw_recovery:
                recover_raw_mappings()

        def extract_wad(path):
            nonlocal wad_candidate_count, wad_duplicate_count
            nonlocal wad_unknown_count, wad_asset_count, wad_bin_count
            nonlocal wad_skn_count, wad_skl_count, wad_decompressed_bytes

            wad = pyRitoFile.wad.WAD().read(path)

            # Use known WAD paths to avoid decompressing already identified
            # non-BIN assets (textures, audio, meshes, etc.). Unknown hashes
            # still need a lightweight content sniff to identify BIN/SKN/SKL.
            wad.un_hash(Storage.hashtables)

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
            if not candidates:
                return

            candidates, duplicates = _unique_wad_payloads(candidates)
            wad_duplicate_count += duplicates
            if not candidates:
                return

            worker_local = threading.local()
            opened_streams = []
            streams_lock = threading.Lock()

            def process_batch(batch):
                stream = getattr(worker_local, 'stream', None)
                if stream is None:
                    stream = pyRitoFile.stream.BytesStream.reader(path)
                    worker_local.stream = stream
                    with streams_lock:
                        opened_streams.append(stream)

                # One output map per batch to reduce temporary allocations.
                target = new_tables()
                stats = {
                    'unknown': 0,
                    'assets': 0,
                    'bin': 0,
                    'skn': 0,
                    'skl': 0,
                    'bytes': 0,
                }
                for chunk in batch:
                    try:
                        if chunk.extension is None:
                            stats['unknown'] += 1
                            prefix = chunk.read_prefix(stream, size=8)
                            extension = pyRitoFile.wad.WADExtensioner.guess_asset_extension(prefix)
                            if extension not in ('bin', 'skn', 'skl'):
                                continue
                            chunk.extension = extension

                        if chunk.extension not in ('bin', 'skn', 'skl'):
                            continue

                        chunk.read_data(stream)
                        stats['bytes'] += chunk.decompressed_size or 0
                        stats['assets'] += 1

                        if chunk.extension == 'bin':
                            stats['bin'] += 1
                            extract_bin(chunk.data, raw=True, target=target)
                        elif chunk.extension == 'skn':
                            stats['skn'] += 1
                            extract_skn(chunk.data, raw=True, target=target)
                        elif chunk.extension == 'skl':
                            stats['skl'] += 1
                            extract_skl(chunk.data, raw=True, target=target)
                    except Exception:
                        # Continue with other assets if one chunk is unsupported.
                        pass
                    finally:
                        chunk.free_data()
                return target, stats

            def merge_batch(result):
                nonlocal wad_unknown_count, wad_asset_count, wad_bin_count
                nonlocal wad_skn_count, wad_skl_count, wad_decompressed_bytes
                extracted, stats = result
                for filename, entries in extracted.items():
                    hashtables[filename].update(entries)
                wad_unknown_count += stats['unknown']
                wad_asset_count += stats['assets']
                wad_bin_count += stats['bin']
                wad_skn_count += stats['skn']
                wad_skl_count += stats['skl']
                wad_decompressed_bytes += stats['bytes']

            try:
                batch_size = 32
                batches = [
                    candidates[start:start + batch_size]
                    for start in range(0, len(candidates), batch_size)
                ]

                # Estimate the parsing work (unknown chunks are mostly just
                # sniffed, so they count for little) to decide whether worker
                # processes are worth their start-up cost.
                estimated_bytes = sum(
                    (chunk.decompressed_size or 0)
                    * (1.0 if chunk.extension is not None else 0.25)
                    for chunk in candidates
                )
                workers = _process_worker_count(len(batches))
                if extract_bin_hashes is None:
                    workers = 1
                if workers >= 2 and estimated_bytes >= PROCESS_MIN_BYTES:
                    from .pyRitoFile import bin_hash_extract as worker_module

                    def merge_records(index, records):
                        batch = batches[index]
                        for chunk, record in zip(batch, records):
                            if record[0] == 'done':
                                _, tables, unknown, size = record
                                for filename, entries in tables.items():
                                    hashtables[filename].update(entries)
                                nonlocal_stats['unknown'] += unknown
                                nonlocal_stats['assets'] += 1
                                nonlocal_stats['bin'] += 1
                                nonlocal_stats['bytes'] += size
                            elif record[0] == 'skip':
                                nonlocal_stats['unknown'] += record[1]
                            else:
                                merge_batch(process_batch([chunk]))

                    nonlocal_stats = {'unknown': 0, 'assets': 0, 'bin': 0, 'bytes': 0}
                    _run_ordered_in_processes(
                        workers, len(batches),
                        lambda pool, index: pool.submit(
                            worker_module.scan_wad_chunk_batch,
                            path, batches[index], bin_hashes, start_game_path,
                        ),
                        merge_records,
                        lambda index: [('defer',)] * len(batches[index]),
                    )
                    wad_unknown_count += nonlocal_stats['unknown']
                    wad_asset_count += nonlocal_stats['assets']
                    wad_bin_count += nonlocal_stats['bin']
                    wad_decompressed_bytes += nonlocal_stats['bytes']
                else:
                    # Pure-Python parsing: threads would only fight over the
                    # GIL, so run the batches one after another.
                    for batch in batches:
                        merge_batch(process_batch(batch))
            finally:
                for stream in opened_streams:
                    try:
                        stream.close()
                    except Exception:
                        pass

        # WAD archives use the parallel chunk path above. For extracted WAD
        # directories/folder selections, parse direct BIN/SKN/SKL files in
        # bounded batches instead of processing every file serially.
        wad_paths = []
        direct_assets = []
        for file_path in file_paths:
            lower_path = file_path.lower()
            if lower_path.endswith('.wad.client'):
                wad_paths.append(file_path)
            elif lower_path.endswith(('.bin', '.skn', '.skl')):
                direct_assets.append(file_path)

        if wad_paths:
            CustomHashes.read_wad_hashes()
        for wad_path in wad_paths:
            wad_count += 1
            extract_wad(wad_path)

        def merge_direct_batch(extracted):
            for filename, entries in extracted.items():
                hashtables[filename].update(entries)

        def process_direct_batch(batch):
            target = new_tables()
            for file_path in batch:
                lower_path = file_path.lower()
                if lower_path.endswith('.bin'):
                    extract_bin(file_path, target=target)
                elif lower_path.endswith('.skn'):
                    extract_skn(file_path, target=target)
                elif lower_path.endswith('.skl'):
                    extract_skl(file_path, target=target)
            return target

        def merge_direct_records(batch, records):
            for file_path, record in zip(batch, records):
                if record[0] == 'done':
                    for filename, entries in record[1].items():
                        hashtables[filename].update(entries)
                else:
                    merge_direct_batch(process_direct_batch([file_path]))

        direct_batches = [
            direct_assets[start:start + 8]
            for start in range(0, len(direct_assets), 8)
        ]
        direct_workers = _process_worker_count(len(direct_batches))
        if extract_bin_hashes is None:
            direct_workers = 1
        try:
            direct_bytes = sum(
                os.path.getsize(p) for p in direct_assets if p.lower().endswith('.bin')
            ) if direct_workers >= 2 else 0
        except OSError:
            direct_bytes = 0
        if direct_workers >= 2 and direct_bytes >= PROCESS_MIN_BYTES:
            from .pyRitoFile import bin_hash_extract as worker_module

            _run_ordered_in_processes(
                direct_workers, len(direct_batches),
                lambda pool, index: pool.submit(
                    worker_module.scan_bin_file_batch,
                    direct_batches[index], bin_hashes, start_game_path,
                ),
                lambda index, records: merge_direct_records(direct_batches[index], records),
                lambda index: [('defer',)] * len(direct_batches[index]),
            )
        else:
            # Pure-Python parsing: run sequentially (threads only add GIL contention).
            for batch in direct_batches:
                merge_direct_batch(process_direct_batch(batch))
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
            blocked_hashes = (
                CustomHashes._read_keys(
                    CDTBHashes.local_file(filename), filename, wanted_hashes
                )
                | CustomHashes._read_keys(
                    CustomHashes.local_file(filename), filename, wanted_hashes
                )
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

        print(
            f'hash_helper: Finish: Extract: {len(file_paths)} input(s), '
            f'{wad_count} WAD(s), {wad_candidate_count} candidate WAD chunks, '
            f'{wad_duplicate_count} duplicate payloads skipped, '
            f'{len(direct_assets)} direct assets, '
            f'{raw_scan_fallback_count} BIN recovery scans; '
            f'{wad_asset_count} assets: {wad_bin_count} BIN, {wad_skn_count} SKN, '
            f'{wad_skl_count} SKL, {wad_unknown_count} unknown candidates, '
            f'{wad_decompressed_bytes / (1024 * 1024):.1f} MiB.'
        )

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
        wanted_bytes = {key.encode('ascii') for key in wanted}
        table = {}
        with open(path, 'rb') as source:
            for line in source:
                key = line[:separator]
                if key not in wanted_bytes:
                    continue
                value = line[separator + 1:].rstrip(b'\r\n')
                if value:
                    table[key.decode('ascii')] = value.decode(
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

        hashtables = {filename: {} for filename in ALL_HASHES}
        source_dirs = (
            ExtractedHashes.local_dir,
            CDTBHashes.local_dir,
            CustomHashes.local_dir,
        )

        remaining = set(hashes32)
        for filename in reversed(BIN_HASHES):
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

        remaining = set(hashes64)
        for filename in reversed(WAD_HASHES):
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
        """Return the subset of `wanted` that _read_table(path) would contain.

        Same row validity rules as _read_table, but without building a
        dictionary of every row (CDTB tables hold millions of them).
        """
        found = set()
        if not wanted or not os.path.isfile(path):
            return found
        sep = get_hash_separator(filename)
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                key = line[:sep]
                if key in wanted:
                    line = line.rstrip('\r\n')
                    if len(line) > sep and key and line[sep + 1:]:
                        found.add(key)
        return found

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
