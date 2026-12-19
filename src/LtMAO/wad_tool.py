from . import lepath, pyRitoFile
import os, json, threading, time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED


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

    # Create the directory structure once before workers start. This preserves
    # file-vs-directory collision handling while avoiding a second WAD file pass.
    for chunk in chunks:
        file_path = lepath.join(raw_dir, chunk.hash)
        os.makedirs(os.path.dirname(file_path), exist_ok=True)

    # Each worker owns a separate file handle (seek operations are not shared)
    # and reuses it for successive chunks. Only a bounded number of decompressed
    # chunks can be in flight, so large WADs do not accumulate in memory.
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

        should_be_hashed = len(os.path.basename(file_path)) > 255
        if os.path.exists(file_path) and os.path.isdir(file_path):
            should_be_hashed = True
        if should_be_hashed:
            basename = pyRitoFile.wad.WADHasher.raw_to_hex(chunk.hash)
            if chunk.extension is not None:
                basename += f'.{chunk.extension}'
            hashed_files[basename] = chunk.hash
            file_path = lepath.join(raw_dir, basename)

        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, 'wb') as output:
            output.write(chunk.data)
        chunk.free_data()

    workers = max(1, min(8, os.cpu_count() or 1))
    max_pending = workers * 2
    pending = set()
    iterator = iter(chunks)
    completed = 0
    last_report = time.monotonic()

    try:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='wad-extract') as pool:
            for _ in range(min(max_pending, len(chunks))):
                try:
                    pending.add(pool.submit(read_chunk, next(iterator)))
                except StopIteration:
                    break

            while pending:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    chunk = future.result()
                    write_chunk(chunk)
                    completed += 1
                    now = time.monotonic()
                    if completed == len(chunks) or completed % 100 == 0 or now - last_report >= 2:
                        print(f'wad_tool: Unpack progress: {completed}/{len(chunks)} chunks')
                        last_report = now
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
    if os.path.isdir(raw_dir):
        for root, dirs, files in os.walk(raw_dir, topdown=False):
            if not dirs and not files:
                os.rmdir(root)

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
    with pyRitoFile.stream.BytesStream.updater(wad_file) as bs:
        for chunk_id, chunk in enumerate(wad.chunks):
            with open(chunk_datas[chunk_id], 'rb') as f:
                chunk_data = f.read()
            chunk.write_data(bs, chunk_id, chunk_hashes[chunk_id], chunk_data, previous_chunks=wad.chunks[:chunk_id])
            chunk.free_data()
            print(f'wad_tool: Finish: Pack: {chunk.hash}')
