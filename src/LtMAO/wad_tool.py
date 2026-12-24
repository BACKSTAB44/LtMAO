from . import hash_helper, lepath, pyRitoFile
import os, json, threading, time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

# Threads are used when chunks average at least this many compressed bytes, or
# when the first SAMPLE_CHUNKS take at least this long each.
THREADED_MIN_AVG_CHUNK_BYTES = 256 * 1024
THREADED_MIN_SECONDS_PER_CHUNK = 0.00025
SAMPLE_CHUNKS = 64
BATCH_CHUNKS = 16


def read_hashtables(wad_files):
    """Names for just the files inside `wad_files`, to pass to unpack().

    Much faster and lighter than loading every row of the hash tables.
    """
    chunks = []
    for wad_file in wad_files:
        try:
            chunks.extend(pyRitoFile.wad.WAD().read(wad_file).chunks)
        except Exception:
            continue    # unpack() reports the error for this file
    # One pass over the tables covers every WAD.
    return hash_helper.Storage.read_hashes_for_wad(pyRitoFile.wad.WAD(chunks=chunks))


def unpack(wad_file, raw_dir, hashtables, filter=None):
    print(f'wad_tool: Start:  Unpack WAD: {wad_file}')
    wad = pyRitoFile.wad.WAD().read(wad_file)
    wad.un_hash(hashtables)
    if filter is None:
        chunks = wad.chunks
    else:
        # A set: checking every chunk against a list takes quadratic time.
        wanted = set(filter)
        chunks = [chunk for chunk in wad.chunks if chunk.hash in wanted]
    hashed_files = {}
    satellite_redirects = {}
    satellite_redirect_errors = {}
    os.makedirs(raw_dir, exist_ok=True)

    # Create every needed directory exactly once (not once per chunk) before any
    # file is written. `created_dirs` also lets us detect "a chunk path is
    # itself a directory" without a stat() per chunk.
    created_dirs = set()
    for chunk in chunks:
        created_dirs.add(os.path.dirname(lepath.join(raw_dir, chunk.hash)))
    for directory in sorted(created_dirs):
        os.makedirs(directory, exist_ok=True)
    # Remember all ancestors too, for the empty-directory cleanup and collision checks.
    all_dirs = set(created_dirs)
    for directory in created_dirs:
        parent = os.path.dirname(directory)
        while parent and parent not in all_dirs and len(parent) >= len(raw_dir):
            all_dirs.add(parent)
            parent = os.path.dirname(parent)

    # Each worker owns a separate file handle (seek operations are not shared)
    # and reuses it for successive chunks.
    worker_local = threading.local()
    opened_streams = []
    streams_lock = threading.Lock()
    stop = threading.Event()

    def read_chunk(chunk):
        stream = getattr(worker_local, 'stream', None)
        if stream is None:
            stream = pyRitoFile.stream.BytesStream.reader(wad_file)
            worker_local.stream = stream
            with streams_lock:
                opened_streams.append(stream)
        try:
            chunk.read_data(stream)
        except Exception as error:
            if chunk.compression_type == pyRitoFile.wad.WADCompressionType.Satellite:
                return str(error)
            raise
        return None

    def extract(chunk):
        """Write one chunk. Returns what belongs in the JSON reports, if any."""
        read_error = read_chunk(chunk)
        if chunk.compression_type == pyRitoFile.wad.WADCompressionType.Satellite:
            chunk.free_data()
            if read_error is None:
                return satellite_redirects, chunk.hash, chunk.redirect
            return satellite_redirect_errors, chunk.hash, read_error

        if chunk.data is None:
            raise ValueError(
                f'wad_tool: Chunk {chunk.hash} produced no data and is not a redirect.'
            )

        file_path = lepath.join(raw_dir, chunk.hash)
        if pyRitoFile.wad.WADHasher.is_hash(chunk.hash) and chunk.extension is not None:
            ext = f'.{chunk.extension}'
            if not file_path.endswith(ext):
                file_path += ext

        def hashed_name():
            basename = pyRitoFile.wad.WADHasher.raw_to_hex(chunk.hash)
            if chunk.extension is not None:
                basename += f'.{chunk.extension}'
            return basename

        renamed = None
        if len(os.path.basename(file_path)) > 255 or file_path in all_dirs:
            renamed = hashed_name()
            file_path = lepath.join(raw_dir, renamed)
        try:
            with open(file_path, 'wb') as output:
                output.write(chunk.data)
        except (IsADirectoryError, PermissionError):
            # Path collides with a directory that already existed on disk
            # (Windows reports this as PermissionError).
            if renamed is not None or not os.path.isdir(file_path):
                raise
            renamed = hashed_name()
            file_path = lepath.join(raw_dir, renamed)
            with open(file_path, 'wb') as output:
                output.write(chunk.data)
        chunk.free_data()
        if renamed is not None:
            return hashed_files, renamed, chunk.hash
        return None

    def extract_batch(batch):
        results = []
        try:
            for chunk in batch:
                if stop.is_set():
                    break
                results.append(extract(chunk))
        except BaseException:
            stop.set()
            raise
        return results

    completed = 0
    total = len(chunks)
    last_report = time.monotonic()

    def record(result):
        nonlocal completed, last_report
        if result is not None:
            report, key, value = result
            report[key] = value
        completed += 1
        now = time.monotonic()
        if completed == total or completed % 100 == 0 or now - last_report >= 2:
            print(f'wad_tool: Unpack progress: {completed}/{total} chunks')
            last_report = now

    # Threads help when each file takes long (big chunks, or slow file writes
    # such as antivirus scanning) and hurt when files are tiny and writes are
    # fast, so decide from how long the first files actually take.
    workers = max(1, min(8, os.cpu_count() or 1))
    # Two chunks with the same path must be written in order.
    if workers > 1 and len({chunk.hash.lower() for chunk in chunks}) != total:
        workers = 1
    compressed_total = sum(chunk.compressed_size or 0 for chunk in chunks)
    big_chunks = compressed_total / max(total, 1) >= THREADED_MIN_AVG_CHUNK_BYTES
    sample = 0 if big_chunks and workers > 1 else min(SAMPLE_CHUNKS, total)

    try:
        started = time.perf_counter()
        for chunk in chunks[:sample]:
            record(extract(chunk))
        slow = sample > 0 and (
            (time.perf_counter() - started) / sample >= THREADED_MIN_SECONDS_PER_CHUNK
        )

        rest = chunks[sample:]
        if workers == 1 or not (big_chunks or slow):
            for chunk in rest:
                record(extract(chunk))
        else:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='wad-extract') as pool:
                # Only a few batches are queued at a time, so closing LtMAO does
                # not leave it unpacking the rest of the WAD in the background.
                pending = deque()

                def collect():
                    for result in pending.popleft().result():
                        record(result)

                try:
                    # Collected in submission order, so the JSON reports stay in
                    # WAD order.
                    for index in range(0, len(rest), BATCH_CHUNKS):
                        pending.append(pool.submit(extract_batch, rest[index:index + BATCH_CHUNKS]))
                        if len(pending) >= workers * 2:
                            collect()
                    while pending:
                        collect()
                except BaseException:
                    stop.set()
                    for future in pending:
                        future.cancel()
                    raise
    finally:
        for stream in opened_streams:
            try:
                stream.close()
            except Exception:
                pass

    # Remove empty directories left by paths that could not be emitted.
    # Deepest first, so a directory emptied by removing its children goes too.
    for directory in sorted(all_dirs, key=len, reverse=True):
        try:
            os.rmdir(directory)
        except OSError:
            pass

    if hashed_files:
        with open(lepath.join(raw_dir, 'hashed_files.json'), 'w', encoding='utf-8') as f:
            json.dump(hashed_files, f, indent=4, ensure_ascii=False)
    if satellite_redirects:
        with open(lepath.join(raw_dir, 'satellite_redirects.json'), 'w', encoding='utf-8') as f:
            json.dump(satellite_redirects, f, indent=4, ensure_ascii=False)
    if satellite_redirect_errors:
        with open(lepath.join(raw_dir, 'satellite_redirect_errors.json'), 'w', encoding='utf-8') as f:
            json.dump(satellite_redirect_errors, f, indent=4, ensure_ascii=False)
    print(
        f'wad_tool: Finish: Unpack WAD: {wad_file} ({completed} chunks, '
        f'{len(satellite_redirects)} satellite redirects, '
        f'{len(satellite_redirect_errors)} invalid redirects)'
    )


def pack(raw_dir, wad_file):
    print(f'wad_tool: Start:  Pack WAD: {raw_dir}')
    # create wad first with only infos
    chunk_datas = []
    chunk_hashes = []
    for root, dirs, files in os.walk(raw_dir):
        for file in files:
            # skip hashed bins json
            if file in (
                'hashed_files.json',
                'satellite_redirects.json',
                'satellite_redirect_errors.json',
            ):
                continue
            file_path = lepath.join(root, file)
            chunk_datas.append(file_path)

            basename = os.path.basename(file)
            relative_path = lepath.rel(file_path, raw_dir)
            if pyRitoFile.wad.WADHasher.is_hash(basename.split('.')[0]) and relative_path == basename:
                file_path = basename.split('.')[0]
                chunk_hashes.append(file_path)
            else:
                chunk_hashes.append(lepath.rel(file_path, raw_dir))
    wad = pyRitoFile.wad.WAD()
    wad.chunks = [pyRitoFile.wad.WADChunk.default() for _ in range(len(chunk_hashes))]
    wad.write(wad_file)
    # Fingerprint -> (chunk id, chunk) of the first chunk seen with it. This
    # replaces a per-chunk linear scan (and list copy) of all previous chunks,
    # which made packing quadratic in the number of files.
    previous_chunks_index = {}
    total = len(wad.chunks)
    last_report = time.monotonic()
    with pyRitoFile.stream.BytesStream.updater(wad_file) as bs:
        for chunk_id, chunk in enumerate(wad.chunks):
            with open(chunk_datas[chunk_id], 'rb') as f:
                chunk_data = f.read()
            chunk.write_data(
                bs, chunk_id, chunk_hashes[chunk_id], chunk_data,
                previous_chunks_index=previous_chunks_index
            )
            previous_chunks_index.setdefault(
                (chunk.checksum, chunk.compressed_size, chunk.decompressed_size),
                (chunk_id, chunk)
            )
            chunk.free_data()
            now = time.monotonic()
            if chunk_id + 1 == total or now - last_report >= 2:
                print(f'wad_tool: Pack progress: {chunk_id + 1}/{total} chunks')
                last_report = now
    print(f'wad_tool: Finish: Pack WAD: {wad_file} ({total} chunks)')
