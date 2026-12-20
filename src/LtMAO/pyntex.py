import os, os.path, json, traceback
from collections import ChainMap
from . import lepath, hash_helper, pyRitoFile


def _normalized_path(path):
    return path.lower().replace('\\', '/')


def unify_path(path):
    """Return a comparable key for either a raw path or a hashed filename."""
    path = _normalized_path(path)
    wad_hasher = pyRitoFile.wad.WADHasher

    if wad_hasher.is_hash(path):
        return path

    basename = os.path.basename(path).split('.', 1)[0]
    if wad_hasher.is_hash(basename):
        return basename

    return wad_hasher.normalized_path_to_hex(path)


def build_local_path_indexes(existing_files):
    """Build both required indexes in one pass.

    local_wad_hashes resolves hashed BIN FILE values to the actual relative
    paths in this directory. path_index resolves already-unhashed references
    (and filenames represented by hashes) to the directory entries.
    """
    local_wad_hashes = {}
    path_index = {}
    wad_hasher = pyRitoFile.wad.WADHasher

    for file_path in existing_files:
        normalized = _normalized_path(file_path)
        file_hash = wad_hasher.normalized_path_to_hex(normalized)
        local_wad_hashes.setdefault(file_hash, normalized)
        path_index.setdefault(unify_path(normalized), file_path)

    return local_wad_hashes, path_index


def build_local_wad_hashes(existing_files):
    """Build temporary WAD hash -> raw path mappings for every local file."""
    local_hashes = {}
    wad_hasher = pyRitoFile.wad.WADHasher
    for file_path in existing_files:
        normalized = _normalized_path(file_path)
        local_hashes.setdefault(
            wad_hasher.normalized_path_to_hex(normalized), normalized
        )
    return local_hashes


def build_path_index(existing_files):
    """Build a hash/path lookup without changing the existing file-state map."""
    path_index = {}
    for file_path in existing_files:
        path_index.setdefault(unify_path(file_path), file_path)
    return path_index


def find_path_in_there(path, there, path_index=None):
    path_key = unify_path(path)
    if path_index is not None:
        return path_index.get(path_key)

    # Compatibility path for callers that do not supply a prebuilt index.
    for file_path in there:
        if path_key == unify_path(file_path):
            return file_path
    return None


def check_if_path_in_there(path, there):
    return find_path_in_there(path, there) is not None


def checK_if_path_is_same(path1, path2):
    return unify_path(path1) == unify_path(path2)


def _resolve_file_hashes(bin_file, hashtables):
    """Resolve only FILE values after the lazy global WAD lookup is loaded.

    BIN class/property hashes were already unhashed on the first pass. Avoid
    walking them again when expanding the FILE lookup layer.
    """
    bin_type = pyRitoFile.bin.BINType
    bin_hasher = pyRitoFile.bin.BINHasher
    list_types = (bin_type.LIST, bin_type.LIST2)
    embed_types = (bin_type.EMBED, bin_type.POINTER)

    def resolve_value(value, value_type):
        if value_type == bin_type.FILE:
            return bin_hasher.hex_to_raw(
                hashtables, value, allow_wide=True
            )

        if value_type in list_types and value is not None:
            value.data = [
                resolve_value(item, value_type) for item in value.data
            ]
            return value

        if value_type in embed_types and value is not None:
            if value.hash_type != '00000000' and value.data is not None:
                for nested_field in value.data:
                    resolve_field(nested_field)
            return value

        if value_type == bin_type.MAP and value is not None:
            value.data = {
                resolve_value(key, value.key_type):
                resolve_value(item, value.value_type)
                for key, item in value.data.items()
            }
            return value

        return value

    def resolve_field(field):
        if field.type in list_types:
            if field.data is not None:
                field.data = [
                    resolve_value(item, field.value_type)
                    for item in field.data
                ]
        elif field.type in embed_types:
            if field.hash_type != '00000000' and field.data is not None:
                for nested_field in field.data:
                    resolve_field(nested_field)
        elif field.type == bin_type.MAP:
            if field.data is not None:
                field.data = {
                    resolve_value(key, field.key_type):
                    resolve_value(item, field.value_type)
                    for key, item in field.data.items()
                }
        elif field.type == bin_type.OPTION:
            if field.data is not None:
                field.data = resolve_value(field.data, field.value_type)
        else:
            field.data = resolve_value(field.data, field.type)

    for entry in bin_file.entries:
        for field in entry.data:
            resolve_field(field)


def parse_bin(
    bin,
    *,
    existing_files=None,
    hashtables=None,
    path_index=None,
    unresolved_file_hashes=None
):
    """Collect referenced assets, using O(1) lookups for known local paths.

    unresolved_file_hashes is populated with FILE hashes that were not
    resolved by the current lookup tables. Directory mode uses this to decide
    whether loading the global WAD hash tables is actually necessary.
    """
    if hashtables is None:
        hashtables = hash_helper.Storage.hashtables
    if existing_files is not None and path_index is None:
        path_index = build_path_index(existing_files)

    bin_type = pyRitoFile.bin.BINType
    is_path_type = (bin_type.STRING, bin_type.FILE)
    is_list_type = (bin_type.LIST, bin_type.LIST2)
    is_embed_type = (bin_type.EMBED, bin_type.POINTER)
    wad_hasher = pyRitoFile.wad.WADHasher

    def parse_value(value, value_type, mentioned_files, mentioned_set):
        if value_type in is_path_type:
            if not isinstance(value, str):
                return

            value = value.lower()
            unresolved_file_hash = (
                value_type == bin_type.FILE and wad_hasher.is_hash(value)
            )
            if unresolved_file_hash:
                if unresolved_file_hashes is not None:
                    unresolved_file_hashes.add(value)

            # An unresolved FILE hash is still a dependency. Keep it in the
            # report even when no hash table can translate it back to a path.
            # The local-path index will match it if the file exists; otherwise
            # parse_entry will place the hash in missing_files.
            if unresolved_file_hash or 'assets/' in value or 'data/' in value:
                if value not in mentioned_set:
                    mentioned_set.add(value)
                    mentioned_files.append(value)

        elif value_type in is_list_type:
            if value is not None:
                for item in value.data:
                    parse_value(item, value_type, mentioned_files, mentioned_set)

        elif value_type in is_embed_type:
            if value is not None and value.data is not None:
                for nested_field in value.data:
                    parse_field(
                        nested_field, mentioned_files, mentioned_set
                    )

        elif value_type == bin_type.MAP:
            if value is not None:
                for key, item in value.data.items():
                    parse_value(
                        key, value.key_type, mentioned_files, mentioned_set
                    )
                    parse_value(
                        item, value.value_type, mentioned_files, mentioned_set
                    )

    def parse_field(field, mentioned_files, mentioned_set):
        if field.type in is_list_type:
            if field.data is not None:
                for item in field.data:
                    parse_value(
                        item, field.value_type, mentioned_files, mentioned_set
                    )

        elif field.type in is_embed_type:
            if field.data is not None:
                for nested_field in field.data:
                    parse_field(
                        nested_field, mentioned_files, mentioned_set
                    )

        elif field.type == bin_type.MAP:
            if field.data is not None:
                for key, value in field.data.items():
                    parse_value(
                        key, field.key_type, mentioned_files, mentioned_set
                    )
                    parse_value(
                        value, field.value_type, mentioned_files, mentioned_set
                    )

        elif field.type == bin_type.OPTION:
            # Optional values can themselves contain paths, lists, or embeds.
            if field.data is not None:
                value = field.data
                if (
                    field.value_type == bin_type.FILE
                    and isinstance(value, str)
                    and wad_hasher.is_hash(value)
                ):
                    value = pyRitoFile.bin.BINHasher.hex_to_raw(
                        hashtables, value, allow_wide=True
                    )
                parse_value(
                    value, field.value_type, mentioned_files, mentioned_set
                )

        else:
            parse_value(
                field.data, field.type, mentioned_files, mentioned_set
            )

    results = []
    for entry in bin.entries:
        mentioned_files = []
        mentioned_set = set()
        missing_files = []

        for field in entry.data:
            parse_field(field, mentioned_files, mentioned_set)

        if existing_files is not None:
            for file in mentioned_files:
                matching_file = find_path_in_there(
                    file, existing_files, path_index
                )
                if matching_file is not None:
                    existing_files[matching_file] = False

                    if file.endswith('.dds'):
                        dirname, basename = (
                            file.rsplit('/', 1) if '/' in file else ('', file)
                        )
                        prefix = f'{dirname}/' if dirname else ''
                        dds2x = f'{prefix}2x_{basename}'
                        dds4x = f'{prefix}4x_{basename}'
                        if dds2x in existing_files:
                            existing_files[dds2x] = False
                        if dds4x in existing_files:
                            existing_files[dds4x] = False
                else:
                    missing_files.append(file)

        if mentioned_files:
            result = {
                'hash': entry.hash,
                'types': entry.type,
                'mentioned_files': mentioned_files,
            }
            if missing_files:
                result['missing_files'] = missing_files
            results.append(result)

    return results


def _build_directory_hashtables(local_wad_hashes, include_global_wad_hashes=False):
    """Create a shallow lookup view; never copy the large hash dictionaries."""
    tables = dict(hash_helper.Storage.hashtables)
    if include_global_wad_hashes:
        # Local files must win over global mappings for this Pyntex run.
        tables['hashes.lcu.txt'] = ChainMap(
            local_wad_hashes,
            hash_helper.Storage.hashtables.get('hashes.lcu.txt', {})
        )
    else:
        tables['hashes.game.txt'] = {}
        tables['hashes.lcu.txt'] = local_wad_hashes
    return tables


def parse_dir(path, delete_junk_files=False):
    res = {}

    # Keep the real paths for I/O, while normalizing only the relative keys.
    file_entries = []
    for root, dirs, files in os.walk(path):
        for filename in files:
            full_file = lepath.join(root, filename)
            relative_file = _normalized_path(lepath.rel(full_file, path))
            file_entries.append((full_file, relative_file))
    file_entries.sort(key=lambda item: item[1])

    existing_files = {relative: True for _, relative in file_entries}

    print('pyntex: Start: Read bin hashes')
    hash_helper.Storage.read_bin_hashes()

    global_wad_hashes_loaded = False
    parsed_bins = 0
    try:
        # Keep the temporary WAD-hash trick: many BIN FILE values are hashed
        # and have no string path in the BIN itself.
        print(f'pyntex: Start: Hash {len(existing_files)} local file paths')
        local_wad_hashes, path_index = build_local_path_indexes(existing_files)

        # The local temporary hashes are the complete initial WAD lookup layer.
        # Global WAD tables are loaded only if an unresolved hashed FILE value
        # needs a readable path for the missing_files report.
        working_hashtables = _build_directory_hashtables(local_wad_hashes)

        for full_file, relative_file in file_entries:
            if not relative_file.endswith('.bin'):
                continue

            try:
                bin_file = pyRitoFile.bin.BIN().read(full_file)
                bin_file.un_hash(working_hashtables)

                unresolved_hashes = set()
                result = parse_bin(
                    bin_file,
                    existing_files=existing_files,
                    hashtables=working_hashtables,
                    path_index=path_index,
                    unresolved_file_hashes=unresolved_hashes
                )

                if unresolved_hashes and not global_wad_hashes_loaded:
                    print(
                        'pyntex: Start: Read global WAD hashes '
                        '(unresolved FILE references found)'
                    )
                    hash_helper.Storage.read_wad_hashes()
                    global_wad_hashes_loaded = True
                    working_hashtables = _build_directory_hashtables(
                        local_wad_hashes, include_global_wad_hashes=True
                    )

                    # Re-unhash only this BIN with the expanded lookup view.
                    # The local overlay remains first, so actual files in this
                    # directory still take precedence over global mappings.
                    _resolve_file_hashes(bin_file, working_hashtables)
                    unresolved_hashes.clear()
                    result = parse_bin(
                        bin_file,
                        existing_files=existing_files,
                        hashtables=working_hashtables,
                        path_index=path_index,
                        unresolved_file_hashes=unresolved_hashes
                    )

                if result:
                    res[relative_file] = result

                existing_files[relative_file] = False
                parsed_bins += 1
                if parsed_bins == 1 or parsed_bins % 100 == 0:
                    print(f'pyntex: Finish: Parsed {parsed_bins} BIN files')

            except Exception as error:
                print(f'pyntex: Error: {full_file}: {error}')
                print(traceback.format_exc())

    finally:
        # Do not leave Pyntex's hash data in Storage for later commands.
        hash_helper.Storage.free_bin_hashes()
        hash_helper.Storage.free_wad_hashes()

    if 'hashed_files.json' in existing_files:
        existing_files['hashed_files.json'] = False

    res['junk_files'] = [
        file for file, is_junk in existing_files.items() if is_junk
    ]

    if delete_junk_files:
        full_paths = {relative: full for full, relative in file_entries}
        for relative_file in res['junk_files']:
            full_file = full_paths.get(
                relative_file, lepath.join(path, relative_file)
            )
            os.remove(full_file)
            print(f'pyntex: Finish: Remove {full_file}')

        for root, dirs, files in os.walk(path, topdown=False):
            if not os.listdir(root):
                os.rmdir(root)
    else:
        json_file = path + '.pyntex.json'
        with open(json_file, 'w+', encoding='utf-8') as output:
            json.dump(res, output, indent=4, ensure_ascii=False)
        print(f'pyntex: Finish: Write {json_file}')


def parse_wad(path, delete_junk_files=False):
    res = {}
    wad = None
    chunk_hashes = None

    try:
        # Keep global WAD mappings loaded throughout BIN parsing: they resolve
        # chunk names and readable paths for dependencies missing from the WAD.
        print('pyntex: Start: Read wad hashes')
        hash_helper.Storage.read_wad_hashes()
        wad = pyRitoFile.wad.WAD().read(path)
        wad.un_hash(hash_helper.Storage.hashtables)

        print('pyntex: Start: Read bin hashes')
        hash_helper.Storage.read_bin_hashes()

        chunk_hashes = {chunk.hash: True for chunk in wad.chunks}
        path_index = build_path_index(chunk_hashes)

        with pyRitoFile.stream.BytesStream.reader(path) as stream:
            for chunk in wad.chunks:
                try:
                    if chunk.extension is None:
                        prefix = chunk.read_prefix(stream, size=8)
                        extension = pyRitoFile.wad.WADExtensioner.guess_asset_extension(
                            prefix
                        )
                        if extension != 'bin':
                            continue
                        chunk.extension = extension

                    # Pyntex only parses BIN chunks. Do not fully decompress
                    # textures, audio, meshes, or other unrelated WAD assets.
                    if chunk.extension != 'bin':
                        continue

                    chunk.read_data(stream)
                    bin_file = pyRitoFile.bin.BIN().read(chunk.data, raw=True)
                    bin_file.un_hash(hash_helper.Storage.hashtables)

                    unresolved_hashes = set()
                    result = parse_bin(
                        bin_file,
                        existing_files=chunk_hashes,
                        hashtables=hash_helper.Storage.hashtables,
                        path_index=path_index,
                        unresolved_file_hashes=unresolved_hashes
                    )

                    if result:
                        res[chunk.hash] = result
                        print(f'pyntex: Finish: Parse {chunk.hash}')

                    chunk_hashes[chunk.hash] = False

                except Exception as error:
                    print(f'pyntex: Error: {chunk.hash}: {error}')
                    print(traceback.format_exc())
                finally:
                    chunk.free_data()

    finally:
        hash_helper.Storage.free_bin_hashes()
        hash_helper.Storage.free_wad_hashes()

    res['junk_files'] = [
        file for file, is_junk in (chunk_hashes or {}).items() if is_junk
    ]

    if delete_junk_files:
        chunk_hashes_to_write = [
            chunk_hash for chunk_hash, is_junk in chunk_hashes.items()
            if not is_junk
        ]

        chunks_by_path = {}
        for chunk in wad.chunks:
            chunks_by_path.setdefault(unify_path(chunk.hash), chunk)

        retained_chunks = [
            chunks_by_path[unify_path(chunk_hash)]
            for chunk_hash in chunk_hashes_to_write
        ]

        temp_path = path + '.pyntextemp'
        temp = pyRitoFile.wad.WAD()
        temp.chunks = [
            pyRitoFile.wad.WADChunk.default()
            for _ in retained_chunks
        ]
        temp.write(temp_path)

        # Fingerprint lookups avoid scanning every earlier chunk for each
        # retained chunk when checking duplicate compressed payloads.
        previous_chunks_index = {}
        try:
            with (
                pyRitoFile.stream.BytesStream.reader(path) as source_stream,
                pyRitoFile.stream.BytesStream.updater(temp_path) as output_stream
            ):
                for chunk_id, (source_chunk, output_chunk) in enumerate(
                    zip(retained_chunks, temp.chunks)
                ):
                    source_chunk.read_data(source_stream)
                    output_chunk.extension = source_chunk.extension
                    output_chunk.redirect = source_chunk.redirect

                    if source_chunk.compression_type == (
                        pyRitoFile.wad.WADCompressionType.Satellite
                    ):
                        redirect_bytes = (source_chunk.redirect or '').encode('utf-8')
                        payload = (
                            len(redirect_bytes).to_bytes(4, 'little')
                            + redirect_bytes
                        )
                        output_chunk.write_data(
                            output_stream,
                            chunk_id,
                            source_chunk.hash,
                            payload,
                            previous_chunks_index=previous_chunks_index,
                            compression_type=(
                                pyRitoFile.wad.WADCompressionType.Satellite
                            )
                        )
                    else:
                        output_chunk.write_data(
                            output_stream,
                            chunk_id,
                            source_chunk.hash,
                            source_chunk.data,
                            previous_chunks_index=previous_chunks_index
                        )

                    fingerprint = (
                        output_chunk.checksum,
                        output_chunk.compressed_size,
                        output_chunk.decompressed_size
                    )
                    previous_chunks_index.setdefault(
                        fingerprint, (chunk_id, output_chunk)
                    )

                    source_chunk.free_data()
                    output_chunk.free_data()
                    print(f'pyntex: Finish: Rebuild {source_chunk.hash}')

            # Replace the original only after the complete rebuilt WAD is closed.
            os.replace(temp_path, path)

        except Exception:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass
            raise

    else:
        json_file = path + '.pyntex.json'
        with open(json_file, 'w+', encoding='utf-8') as output:
            json.dump(res, output, indent=4, ensure_ascii=False)
        print(f'pyntex: Finish: Write {json_file}')


def parse(path, delete_junk_files=False):
    if os.path.isdir(path):
        parse_dir(path, delete_junk_files)
    elif path.endswith('.wad.client'):
        parse_wad(path, delete_junk_files)
