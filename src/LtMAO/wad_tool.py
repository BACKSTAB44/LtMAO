from . import lepath, pyRitoFile
import os, json, threading, time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

# Average compressed chunk size above which threaded extraction beats inline.
THREADED_MIN_AVG_CHUNK_BYTES = 256 * 1024


def unpack(wad_file, raw_dir, hashtables, filter=None):
    print(f'wad_tool: Start:  Unpack WAD: {wad_file}')
    wad = pyRitoFile.wad.WAD().read(wad_file)
    wad.un_hash(hashtables)
    chunks = wad.chunks if filter is None else [
        chunk for chunk in wad.chunks if chunk.hash in filter
    ]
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
                return chunk, str(error)
            raise
        return chunk, None

    def write_chunk(result):
        chunk, read_error = result
        if chunk.compression_type == pyRitoFile.wad.WADCompressionType.Satellite:
            if read_error is None:
                satellite_redirects[chunk.hash] = chunk.redirect
            else:
                satellite_redirect_errors[chunk.hash] = read_error
            chunk.free_data()
            return

        if read_error is not None:
            raise RuntimeError(
                f'wad_tool: Failed to read chunk {chunk.hash}: {read_error}'
            )
        if chunk.data is None:
            raise ValueError(
                f'wad_tool: Chunk {chunk.hash} produced no data and is not a redirect.'
            )

        file_path = lepath.join(raw_dir, chunk.hash)
        if pyRitoFile.wad.WADHasher.is_hash(chunk.hash) and chunk.extension is not None:
            ext = f'.{chunk.extension}'
            if not file_path.endswith(ext):
                file_path += ext

        should_be_hashed = (
            len(os.path.basename(file_path)) > 255 or file_path in all_dirs
        )
        hashed_path = None
        if should_be_hashed:
            basename = pyRitoFile.wad.WADHasher.raw_to_hex(chunk.hash)
            if chunk.extension is not None:
                basename += f'.{chunk.extension}'
            hashed_path = lepath.join(raw_dir, basename)
            hashed_files[basename] = chunk.hash
            file_path = hashed_path
        try:
            with open(file_path, 'wb') as output:
                output.write(chunk.data)
        except (IsADirectoryError, PermissionError):
            # Path collides with a directory that already existed on disk
            # (Windows reports this as PermissionError).
            if hashed_path is not None or not os.path.isdir(file_path):
                raise
            basename = pyRitoFile.wad.WADHasher.raw_to_hex(chunk.hash)
            if chunk.extension is not None:
                basename += f'.{chunk.extension}'
            hashed_files[basename] = chunk.hash
            with open(lepath.join(raw_dir, basename), 'wb') as output:
                output.write(chunk.data)
        chunk.free_data()

    completed = 0
    total = len(chunks)
    last_report = time.monotonic()

    def report(force=False):
        nonlocal last_report
        now = time.monotonic()
        if force or completed % 100 == 0 or now - last_report >= 2:
            print(f'wad_tool: Unpack progress: {completed}/{total} chunks')
            last_report = now

    # Threads only pay off when chunks are big enough that decompression
    # dominates; for many small chunks the hand-off overhead is larger than the
    # work (measured ~2-3x slower than serial), so extract them inline.
    workers = max(1, min(8, os.cpu_count() or 1))
    compressed_total = sum(chunk.compressed_size or 0 for chunk in chunks)
    use_threads = (
        workers > 1
        and total >= workers
        and compressed_total / max(total, 1) >= THREADED_MIN_AVG_CHUNK_BYTES
    )

    try:
        if not use_threads:
            for chunk in chunks:
                write_chunk(read_chunk(chunk))
                completed += 1
                report(completed == total)
        else:
            max_pending = workers * 2
            pending = set()
            iterator = iter(chunks)
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='wad-extract') as pool:
                for _ in range(min(max_pending, total)):
                    try:
                        pending.add(pool.submit(read_chunk, next(iterator)))
                    except StopIteration:
                        break
                while pending:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for future in done:
                        write_chunk(future.result())
                        completed += 1
                        report(completed == total)
                        try:
                            pending.add(pool.submit(read_chunk, next(iterator)))
                        except StopIteration:
                            pass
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
