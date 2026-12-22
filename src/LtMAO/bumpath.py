"""Repath BIN asset references and their source files.

The Qt frontend keeps LtMAO's existing workflow.  This module provides the
Bumpath engine: source indexing, cached/cycle-safe dependency scanning,
string and hashed-reference repathing, linked BIN combining, VFX splitting,
and preserving shared asset paths across linked BINs.
"""
from LtMAO import lepath, pyRitoFile, hash_helper

import copy
import json
import os
from collections import deque
import re
import shutil
import threading


BINType = pyRitoFile.bin.BINType
BINHasher = pyRitoFile.bin.BINHasher
WADHasher = pyRitoFile.wad.WADHasher
MAX_VALUE_DEPTH = 64
MAX_SOURCE_KEY_CACHE_ENTRIES = 32768
MAX_REPATH_CACHE_ENTRIES = 32768
_CACHE_MISS = object()
DEFAULT_PREFIX = "bum"
AUDIO_FILE_EXTENSIONS = (".bnk", ".wpk", ".wem", ".ogg", ".wav", ".mp3")
OPTIONAL_AUDIO_EXTENSIONS = (".bnk", ".wpk")


def _normalize(path):
    return str(path).replace("\\", "/").strip().lower()


def _relative_path(path):
    return _normalize(path).lstrip("/")


def _long_path(path):
    """Return a Windows extended-length path without changing normal paths."""
    value = os.path.abspath(os.fspath(path))
    if os.name != "nt" or value.startswith("\\\\?\\"):
        return value
    if value.startswith("\\\\"):
        return "\\\\?\\UNC\\" + value.lstrip("\\")
    return "\\\\?\\" + value


def unify_path(path):
    """Return the canonical WAD path key for a raw or already-hashed path."""
    value = _relative_path(path)
    if WADHasher.is_hash(value):
        return value
    basename = value.rsplit("/", 1)[-1].split(".", 1)[0]
    if WADHasher.is_hash(basename):
        return basename
    return WADHasher.raw_to_hex(value)


def root_skin_index(path):
    """Return the SkinN index for data/characters/<folder>/skins/SkinN.bin."""
    parts = _relative_path(path).split("/")
    if (
        len(parts) != 5
        or parts[0] != "data"
        or parts[1] != "characters"
        or parts[3] != "skins"
    ):
        return None
    match = re.fullmatch(r"skin(\d+)\.bin", parts[4])
    return int(match.group(1)) if match else None


def is_character_bin(path):
    """True for a champion root BIN (characters/name/name.bin)."""
    value = _normalize(path)
    if not value.endswith(".bin"):
        return False
    parts = [part for part in value.split("/") if part]
    try:
        characters_index = parts.index("characters")
    except ValueError:
        return False
    # A character root BIN must sit directly in the champion folder and
    # share that folder's name; nested skin/effect BINs are not roots.
    return (
        len(parts) == characters_index + 3
        and parts[characters_index + 1]
        == os.path.splitext(parts[characters_index + 2])[0]
    )


def bum_path(path, prefix):
    """Insert prefix after the first segment, without inserting it twice."""
    value = str(path).replace("\\", "/")
    prefix = str(prefix or "").strip().strip("/")
    if not value or not prefix:
        return value
    parts = value.split("/")
    if len(parts) >= 2 and parts[1].casefold() == prefix.casefold():
        return value
    if parts and parts[0].casefold() == prefix.casefold():
        return value
    if len(parts) >= 2:
        parts.insert(1, prefix)
        return "/".join(parts)
    return prefix + "/" + value


def _is_asset_string(value):
    if not isinstance(value, str):
        return False
    lower = _normalize(value)
    # Quartz's Bumpath mutates actual game asset/data paths, not arbitrary
    # filenames that merely happen to have an asset-like extension.
    return "assets/" in lower or "data/" in lower


def _is_repathable_path(value):
    """True for paths Quartz repaths, including linked BIN paths."""
    if not isinstance(value, str):
        return False
    lower = _normalize(value)
    return "assets/" in lower or "data/" in lower


def _is_copyable_asset(value):
    return _is_repathable_path(value) and not _normalize(value).endswith(".bin")


def _is_audio_file(value):
    """Recognize standalone audio/bank payloads referenced by BINs."""
    return (
        isinstance(value, str)
        and _normalize(value).endswith(AUDIO_FILE_EXTENSIONS)
    )


def _is_optional_audio_file(value):
    """BNK/WPK files may be intentionally absent from a selected source set."""
    return (
        isinstance(value, str)
        and _normalize(value).endswith(OPTIONAL_AUDIO_EXTENSIONS)
    )


def _hash_text(value):
    return isinstance(value, str) and len(value) in (8, 16) and all(
        char in "0123456789abcdefABCDEF" for char in value
    )


def _resolve_hashed_path(
    value, value_type, hashtables, custom_file_paths=None, resolved_cache=None,
    lazy_wad_hashes=False,
):
    """Resolve a typed BIN path hash to its original path when known."""
    if not _hash_text(value):
        return None
    key = value.lower()
    cache_key = (value_type, key)
    if resolved_cache is not None and cache_key in resolved_cache:
        return resolved_cache[cache_key]

    # Scans load the four BIN tables first. The two WAD tables are loaded only
    # if a reachable BIN actually contains a FILE value that needs resolving.
    if (
        value_type == BINType.FILE
        and lazy_wad_hashes
        and resolved_cache is not None
        and key not in (custom_file_paths or {})
    ):
        loaded_key = ("__bumpath_internal__", "wad_hashes_loaded")
        if not resolved_cache.get(loaded_key):
            hash_helper.Storage.read_wad_hashes()
            resolved_cache[loaded_key] = True

    custom_file_paths = custom_file_paths or {}
    if value_type == BINType.FILE:
        if key in custom_file_paths:
            resolved = custom_file_paths[key]
        else:
            resolved = WADHasher.hex_to_raw(hashtables, key)
    elif value_type in (BINType.HASH, BINType.LINK):
        resolved = BINHasher.hex_to_raw(hashtables, key)
    else:
        resolved = None

    if not isinstance(resolved, str) or _hash_text(resolved):
        resolved = None
    if resolved_cache is not None:
        resolved_cache[cache_key] = resolved
    return resolved


def _value_field(value):
    """Nested complex values are represented by BINField instances."""
    return isinstance(value, pyRitoFile.bin.BINField)


def _walk_typed_paths(value, value_type, hashtables, output, depth=0,
                      custom_file_paths=None, resolved_cache=None,
                      lazy_wad_hashes=False):
    """Append (path, kind) tuples found inside a typed BIN value or field."""
    if depth >= MAX_VALUE_DEPTH:
        return

    # Scalar fields arrive wrapped as BINField at the entry/patch boundary,
    # but list/map scalar members are already raw Python values.
    if value_type in (BINType.STRING, BINType.FILE, BINType.HASH, BINType.LINK):
        raw = value.data if _value_field(value) else value
        if value_type == BINType.STRING:
            if _is_asset_string(raw):
                output.append((raw, "string"))
        else:
            path = _resolve_hashed_path(
                raw, value_type, hashtables, custom_file_paths, resolved_cache,
                lazy_wad_hashes,
            )
            if path and _is_asset_string(path):
                output.append((
                    path,
                    "file" if value_type == BINType.FILE else "hash"
                ))
        return

    if not _value_field(value):
        return
    next_depth = depth + 1
    if value_type in (BINType.LIST, BINType.LIST2):
        for item in value.data or ():
            _walk_typed_paths(
                item, value.value_type, hashtables, output, next_depth,
                custom_file_paths, resolved_cache, lazy_wad_hashes
            )
    elif value_type in (BINType.POINTER, BINType.EMBED):
        for nested_field in value.data or ():
            _walk_typed_paths(
                nested_field, nested_field.type, hashtables, output,
                next_depth, custom_file_paths, resolved_cache,
                lazy_wad_hashes,
            )
    elif value_type == BINType.MAP:
        for key, item in (value.data or {}).items():
            _walk_typed_paths(
                key, value.key_type, hashtables, output, next_depth,
                custom_file_paths, resolved_cache, lazy_wad_hashes
            )
            _walk_typed_paths(
                item, value.value_type, hashtables, output, next_depth,
                custom_file_paths, resolved_cache, lazy_wad_hashes
            )
    elif value_type == BINType.OPTION and value.data is not None:
        _walk_typed_paths(
            value.data, value.value_type, hashtables, output, next_depth,
            custom_file_paths, resolved_cache, lazy_wad_hashes
        )


def _walk_field_paths(field, hashtables, output, depth=0,
                      custom_file_paths=None, resolved_cache=None,
                      lazy_wad_hashes=False):
    _walk_typed_paths(
        field, field.type, hashtables, output, depth,
        custom_file_paths, resolved_cache, lazy_wad_hashes
    )


def _collect_bin_paths(bin_file, hashtables, custom_file_paths=None,
                       resolved_cache=None, lazy_wad_hashes=False):
    paths = []
    for entry in bin_file.entries or ():
        for field in entry.data or ():
            _walk_field_paths(
                field, hashtables, paths, 0, custom_file_paths, resolved_cache,
                lazy_wad_hashes,
            )
    for patch in bin_file.patches or ():
        _walk_typed_paths(
            patch.data, patch.type, hashtables, paths, 0,
            custom_file_paths, resolved_cache, lazy_wad_hashes
        )
    return paths


def flat_list_linked_bins(source_unify_file, linked_bins):
    """Flatten a linked-BIN graph once, with cycle protection."""
    result = []
    seen = {source_unify_file}
    stack = list(reversed(linked_bins.get(source_unify_file, ())))
    while stack:
        linked = stack.pop()
        if linked in seen:
            continue
        seen.add(linked)
        result.append(linked)
        stack.extend(reversed(linked_bins.get(linked, ())))
    return result


def _strip_prefix_segment(path):
    parts = [part for part in _relative_path(path).split("/") if part]
    if len(parts) < 3 or parts[0] not in ("data", "assets"):
        return _relative_path(path)
    return "/".join([parts[0], *parts[2:]])


def _inside_directory(root, path):
    root_abs = os.path.abspath(root)
    path_abs = os.path.abspath(path)
    try:
        return os.path.commonpath((root_abs, path_abs)) == root_abs
    except ValueError:
        return False


def _safe_join(root, relative):
    normalized = str(relative).replace("\\", "/").lstrip("/")
    destination = os.path.abspath(os.path.join(root, *normalized.split("/")))
    if not _inside_directory(root, destination):
        raise ValueError(f"Refusing to write outside output directory: {relative}")
    return destination


def _read_bin(path):
    return pyRitoFile.bin.BIN().read(
        _long_path(path),
        skip_ambiguous_entries=True,
        fast_hash_width=True,
    )


def _write_bin(bin_file, path):
    parent = os.path.dirname(os.fspath(path))
    if parent:
        os.makedirs(_long_path(parent), exist_ok=True)
    bin_file.write(_long_path(path))


def _copy_file(source, destination, created_dirs=None):
    parent = os.path.dirname(os.fspath(destination))
    if parent:
        cache_key = os.path.normcase(os.path.abspath(parent))
        if created_dirs is None or cache_key not in created_dirs:
            os.makedirs(_long_path(parent), exist_ok=True)
            if created_dirs is not None:
                created_dirs.add(cache_key)
    shutil.copy2(_long_path(source), _long_path(destination))


def _move_file(source, destination):
    os.makedirs(_long_path(os.path.dirname(destination)), exist_ok=True)
    try:
        os.replace(_long_path(source), _long_path(destination))
    except OSError:
        shutil.copy2(_long_path(source), _long_path(destination))
        try:
            os.remove(_long_path(source))
        except OSError:
            pass


class Bum:
    def __init__(self):
        self.source_dirs = []
        self.source_files = {}
        # All non-champion-root BINs remain indexed for linked dependency reads.
        self.source_bins = {}
        # Numeric SkinN -> all matching root BIN keys across character folders.
        self.source_skins = {}
        self.scanned_tree = {}
        self.entry_prefix = {}
        self.entry_name = {}
        self.linked_bins = {}
        self.default_prefix = DEFAULT_PREFIX
        self._asset_prefixes = {}
        self._resolved_path_cache = None

        self._relative_files = {}
        self._custom_file_paths = {}
        self._source_key_cache = {}
        self._repath_value_cache = None
        self._scan_cache = {}
        self._scan_lock = threading.RLock()

    def reset(self):
        with self._scan_lock:
            self.source_dirs = []
            self.source_files = {}
            self.source_bins = {}
            self.source_skins = {}
            self.scanned_tree = {}
            self.entry_prefix = {}
            self.entry_name = {}
            self.linked_bins = {}
            self._asset_prefixes = {}
            self._resolved_path_cache = None
            self._relative_files = {}
            self._custom_file_paths = {}
            self._source_key_cache = {}
            self._repath_value_cache = None
            self._scan_cache = {}

    def _index_source_file(self, full_path, relative_path):
        relative_path = _relative_path(relative_path)
        key = unify_path(relative_path)
        if key not in self.source_files:
            self.source_files[key] = (full_path, relative_path)
        self._relative_files.setdefault(relative_path, key)
        # For ordinary paths unify_path() already computed this exact XXH64.
        # Only hashed filenames need a second hash of the full relative path.
        basename = relative_path.rsplit("/", 1)[-1].split(".", 1)[0]
        if WADHasher.is_hash(relative_path) or WADHasher.is_hash(basename):
            local_file_hash = WADHasher.normalized_path_to_hex(relative_path)
        else:
            local_file_hash = key
        self._custom_file_paths.setdefault(local_file_hash, relative_path)
        if relative_path.endswith(".bin") and not is_character_bin(relative_path):
            self.source_bins.setdefault(key, False)

        skin_index = root_skin_index(relative_path)
        if skin_index is not None:
            skin_keys = self.source_skins.setdefault(skin_index, [])
            if key not in skin_keys:
                skin_keys.append(key)

    def _load_custom_file_paths(self, source_dir):
        files_txt = os.path.join(source_dir, "files.txt")
        try:
            with open(_long_path(files_txt), "r", encoding="utf-8-sig") as handle:
                for line in handle:
                    path = line.strip().replace("\\", "/")
                    if path and not path.startswith("#"):
                        normalized_path = _relative_path(path)
                        if normalized_path in self._relative_files:
                            continue
                        self._custom_file_paths.setdefault(
                            WADHasher.normalized_path_to_hex(normalized_path),
                            normalized_path,
                        )
        except (OSError, UnicodeError):
            pass

    def _load_hashed_files_map(self, source_dir):
        manifest = os.path.join(source_dir, "hashed_files.json")
        try:
            with open(_long_path(manifest), "r", encoding="utf-8-sig") as handle:
                mapping = json.load(handle)
        except (OSError, UnicodeError, json.JSONDecodeError):
            return
        if not isinstance(mapping, dict):
            return
        for hashed_name, original_path in mapping.items():
            if not isinstance(hashed_name, str) or not isinstance(original_path, str):
                continue
            full_path = os.path.join(source_dir, *hashed_name.replace("\\", "/").split("/"))
            if os.path.isfile(_long_path(full_path)):
                self._index_source_file(full_path, original_path)

    def add_source_dirs(self, source_dirs):
        with self._scan_lock:
            for source_dir in source_dirs:
                source_dir = os.path.abspath(os.fspath(source_dir))
                if source_dir in self.source_dirs or not os.path.isdir(_long_path(source_dir)):
                    continue
                self.source_dirs.append(source_dir)
                # Stream the directory walk. lepath.walk() materializes every
                # filename before indexing starts, which wastes memory and delays
                # progress on large mod folders.
                for root, _dirs, files in os.walk(source_dir, topdown=False):
                    for filename in files:
                        full_file = os.path.join(root, filename)
                        short_file = lepath.rel(full_file, source_dir)
                        self._index_source_file(full_file, short_file)
                self._load_hashed_files_map(source_dir)
                self._load_custom_file_paths(source_dir)
            # A new folder can satisfy old links or replace an index alias.
            # Rebuild only metadata; the next scan will parse the new graph once.
            self._scan_cache.clear()
            self._source_key_cache.clear()
            self.scanned_tree = {}

    def _source_key(self, path):
        normalized = _relative_path(path)
        cached = self._source_key_cache.get(normalized, _CACHE_MISS)
        if cached is not _CACHE_MISS:
            return cached

        key = self._relative_files.get(normalized)
        if key is None:
            key = unify_path(normalized)
            if key not in self.source_files:
                key = None

        # Missing paths are cached too: base-game references often repeat
        # across many BIN fields, and hashing each one again is unnecessary.
        if len(self._source_key_cache) < MAX_SOURCE_KEY_CACHE_ENTRIES:
            self._source_key_cache[normalized] = key
        return key

    def _copy_unchanged_audio_files(self, output_dir, created_dirs=None):
        """Copy selected audio files byte-for-byte to their original paths."""
        copied = set()
        for source_file, relative_path in self.source_files.values():
            if not _is_audio_file(relative_path):
                continue
            output_rel = _relative_path(relative_path)
            if output_rel in copied:
                continue
            copied.add(output_rel)
            destination = _safe_join(output_dir, output_rel)
            _copy_file(source_file, destination, created_dirs=created_dirs)
        return len(copied)

    def _write_files_manifest(self, output_dir):
        """Write the file manifest and remove empty output folders in one walk."""
        paths = set()
        output_root = _long_path(output_dir)
        empty_directories = set()

        # A bottom-up traversal lets us prune directories after their children
        # have been visited, avoiding a second full walk of large mod outputs.
        for root, dirs, files in os.walk(output_root, topdown=False):
            for filename in files:
                full_path = os.path.join(root, filename)
                relative_path = _relative_path(
                    os.path.relpath(full_path, output_root)
                )
                if relative_path and relative_path != "files.txt":
                    paths.add(relative_path)

            remaining_dirs = []
            for directory in dirs:
                child = os.path.join(root, directory)
                if child in empty_directories:
                    try:
                        os.rmdir(_long_path(child))
                        empty_directories.discard(child)
                        continue
                    except OSError:
                        pass
                elif os.path.islink(child):
                    # os.walk does not descend through directory symlinks.
                    # Preserve the old cleanup behavior for an empty symlink.
                    try:
                        if not os.listdir(_long_path(child)):
                            os.rmdir(_long_path(child))
                            continue
                    except OSError:
                        pass
                remaining_dirs.append(directory)

            if root != output_root and not files and not remaining_dirs:
                empty_directories.add(root)

        sorted_paths = sorted(paths)
        files_txt = os.path.join(output_dir, "files.txt")
        with open(_long_path(files_txt), "w", encoding="utf-8", newline="\n") as handle:
            if sorted_paths:
                handle.write("\n".join(sorted_paths) + "\n")
        return len(sorted_paths)

    def _file_signature(self, full_path):
        try:
            stat = os.stat(_long_path(full_path))
            return stat.st_size, getattr(
                stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000)
            )
        except OSError:
            return None

    def _scan_requires_hashes(self, selected):
        """Load hash tables only if the reachable BIN graph needs a fresh parse."""
        queue = deque(selected)
        visited = set()
        while queue:
            key = queue.popleft()
            if key in visited:
                continue
            visited.add(key)
            source = self.source_files.get(key)
            if source is None:
                continue
            signature = self._file_signature(source[0])
            cached = self._scan_cache.get(key)
            if cached is None or cached[0] != signature:
                return True
            for link in cached[1].get("links", ()):
                if is_character_bin(link):
                    continue
                linked_key = self._source_key(link)
                if linked_key is not None and linked_key not in visited:
                    queue.append(linked_key)
        return False

    def _cached_scan_metadata(self, unify_file, lazy_wad_hashes=False):
        source = self.source_files.get(unify_file)
        if source is None:
            return None
        full_path, relative_path = source
        signature = self._file_signature(full_path)
        cached = self._scan_cache.get(unify_file)
        if cached and cached[0] == signature:
            return cached[1]
        if signature is None:
            return None

        try:
            scan_data = pyRitoFile.bin.BIN().read_scan_metadata(
                _long_path(full_path),
                skip_ambiguous_entries=True,
            )
        except Exception:
            # Preserve compatibility with unusual legacy or malformed BINs.
            # The optimized reader avoids full BINField trees for normal files;
            # the established reader remains authoritative outside that path.
            bin_file = _read_bin(full_path)
            scan_data = {
                "links": list(bin_file.links or ()),
                "entries": [
                    {
                        "hash": str(entry.hash),
                        "values": [
                            (field, field.type) for field in (entry.data or ())
                        ],
                    }
                    for entry in (bin_file.entries or ())
                ],
                "patch_values": [
                    (patch.data, patch.type) for patch in (bin_file.patches or ())
                ],
            }

        links = list(scan_data.get("links") or ())
        entries = []
        for entry in scan_data.get("entries") or ():
            entry_hash = str(entry.get("hash"))
            entry_name = BINHasher.hex_to_raw(
                hash_helper.Storage.hashtables, entry_hash
            )
            found = []
            for value, value_type in entry.get("values") or ():
                _walk_typed_paths(
                    value, value_type, hash_helper.Storage.hashtables, found, 0,
                    self._custom_file_paths, self._resolved_path_cache,
                    lazy_wad_hashes,
                )

            refs = []
            seen_refs = set()
            for path, _kind in found:
                if not _is_copyable_asset(path):
                    continue
                ref_key = _relative_path(path)
                if ref_key not in seen_refs:
                    seen_refs.add(ref_key)
                    refs.append(path)

            entries.append({
                "hash": entry_hash,
                "name": str(entry_name),
                "references": refs,
            })

        patch_refs = {}
        for value, value_type in scan_data.get("patch_values") or ():
            found = []
            _walk_typed_paths(
                value, value_type, hash_helper.Storage.hashtables,
                found, 0, self._custom_file_paths, self._resolved_path_cache,
                lazy_wad_hashes,
            )
            for path, _kind in found:
                if _is_copyable_asset(path):
                    patch_refs.setdefault(_relative_path(path), path)

        if patch_refs:
            entries.append({
                "hash": "__patches__",
                "name": "BIN patch references",
                "references": list(patch_refs.values()),
            })

        self._scan_cache[unify_file] = (
            signature,
            {
                "relative_path": relative_path,
                "links": links,
                "entries": entries,
            },
        )
        return self._scan_cache[unify_file][1]

    def scan(self, selected_bins=None, keep_hash_cache=False):
        """Return a cached dependency scan for the requested source BINs."""
        with self._scan_lock:
            if selected_bins is None:
                selected = [
                    key for key, checked in self.source_bins.items() if checked
                ]
            else:
                selected = list(selected_bins)
            selected = [
                key for key in selected
                if key in self.source_files
                and not is_character_bin(self.source_files[key][1])
            ]

            self.scanned_tree = {"All_BINs": {}}
            self.entry_prefix["All_BINs"] = "Uneditable"
            self.entry_name["All_BINs"] = "All_BINs"
            self.linked_bins = {}
            if not selected:
                return self.scanned_tree

            self._resolved_path_cache = {}
            needs_hashes = self._scan_requires_hashes(selected)
            if needs_hashes:
                hash_helper.Storage.read_bin_hashes()
            try:
                queue = deque(selected)
                visited = set()
                entry_reference_keys = {}
                all_bins = self.scanned_tree["All_BINs"]

                while queue:
                    unify_file = queue.popleft()
                    if unify_file in visited:
                        continue
                    visited.add(unify_file)
                    source = self.source_files.get(unify_file)
                    if source is None:
                        continue
                    full_path, relative_path = source
                    all_bins[unify_file] = (True, relative_path)
                    self.linked_bins.setdefault(unify_file, [])

                    try:
                        metadata = self._cached_scan_metadata(
                            unify_file, lazy_wad_hashes=True
                        )
                    except Exception as error:
                        print(f"bumpath: Warning: Could not scan {relative_path}: {error}")
                        self._scan_cache[unify_file] = (
                            self._file_signature(full_path),
                            {"relative_path": relative_path, "links": [], "entries": []},
                        )
                        continue
                    if metadata is None:
                        continue

                    for link in metadata["links"]:
                        if is_character_bin(link):
                            continue
                        linked_key = self._source_key(link)
                        display_key = linked_key or unify_path(link)
                        exists = linked_key is not None
                        all_bins[display_key] = (exists, link)
                        if exists:
                            self.linked_bins[unify_file].append(linked_key)
                            if linked_key not in visited:
                                queue.append(linked_key)

                    for item in metadata["entries"]:
                        entry_hash = item["hash"]
                        self.entry_name.setdefault(entry_hash, item["name"])
                        self.entry_prefix.setdefault(
                            entry_hash,
                            self.default_prefix
                        )
                        entry_refs = self.scanned_tree.setdefault(entry_hash, [])
                        seen_refs = entry_reference_keys.setdefault(entry_hash, set())
                        for path in item["references"]:
                            key = self._source_key(path)
                            unify_ref = key or unify_path(path)
                            if unify_ref not in seen_refs:
                                seen_refs.add(unify_ref)
                                entry_refs.append((key is not None, path))

                self.scanned_tree["All_BINs"] = list(all_bins.values())
                self.scanned_tree = dict(sorted(
                    self.scanned_tree.items(),
                    key=lambda item: self.entry_name.get(item[0], item[0])
                ))
                return self.scanned_tree
            finally:
                self._resolved_path_cache = None
                if needs_hashes and not keep_hash_cache:
                    hash_helper.Storage.free_all_hashes()

    def _resolve_path(self, value, value_type, hashtables):
        return _resolve_hashed_path(
            value, value_type, hashtables, self._custom_file_paths,
            self._resolved_path_cache
        )

    def _prefix_for_entry(self, entry_hash):
        """Resolve an entry prefix using the same string key stored by scan()."""
        prefix = self.entry_prefix.get(str(entry_hash), self.default_prefix)
        if not prefix or prefix == "Uneditable":
            return self.default_prefix
        return str(prefix)

    def _build_asset_prefix_map(self, references):
        """Choose one deterministic output prefix for each shared source asset."""
        candidates = {}
        for path, prefix in references:
            key = _relative_path(path)
            value = str(prefix or self.default_prefix).strip().strip("/")
            if not value or value == "Uneditable":
                value = self.default_prefix
            candidates.setdefault(key, set()).add(value)

        def priority(value):
            # A custom assignment wins over the default if the same asset is
            # referenced from multiple BIN entries.
            return (
                value.casefold() != self.default_prefix.casefold(),
                value.casefold(),
                value,
            )

        return {
            path: sorted(prefixes, key=priority)[0]
            for path, prefixes in candidates.items()
        }

    def _skip_audio_reference(self, path, skip_audio_files=False):
        if not _is_audio_file(path):
            return False
        # When enabled, preserve audio references in their original typed form:
        # do not repath or copy the payload, and do not add it to files.txt.
        # BNK/WPK payloads are also left alone so the base-game asset can still
        # resolve instead of pointing at a copied file that does not exist.
        if skip_audio_files:
            return True
        return _is_optional_audio_file(path) and self._source_key(path) is None

    def _collect_references_for_bin(self, bin_file, hashtables,
                                    skip_audio_files=False):
        references = set()
        for entry in bin_file.entries or ():
            prefix = self._prefix_for_entry(entry.hash)
            for field in entry.data or ():
                found = []
                _walk_field_paths(
                    field, hashtables, found, 0, self._custom_file_paths,
                    self._resolved_path_cache
                )
                for path, kind in found:
                    if self._skip_audio_reference(path, skip_audio_files):
                        continue
                    if _is_copyable_asset(path):
                        references.add((path, prefix))
        for patch in bin_file.patches or ():
            found = []
            _walk_typed_paths(
                patch.data, patch.type, hashtables, found, 0,
                self._custom_file_paths, self._resolved_path_cache
            )
            for path, kind in found:
                if self._skip_audio_reference(path, skip_audio_files):
                    continue
                if _is_copyable_asset(path):
                    references.add((path, self._prefix_for_entry("__patches__")))
        return references



    def _repath_typed_value(self, value, value_type, prefix, hashtables,
                            file_hash_paths, depth=0,
                            skip_audio_files=False):
        if depth >= MAX_VALUE_DEPTH:
            return value

        if value_type in (BINType.STRING, BINType.FILE, BINType.HASH, BINType.LINK):
            is_field = _value_field(value)
            raw = value.data if is_field else value
            updated = raw
            hash_path = None
            cache_key = None
            cache = self._repath_value_cache
            if cache is not None and isinstance(raw, str):
                cache_key = (value_type, raw, prefix, bool(skip_audio_files))
                cached = cache.get(cache_key, _CACHE_MISS)
                if cached is not _CACHE_MISS:
                    cached_value, cached_hash_path = cached
                    if cached_hash_path is not None:
                        file_hash_paths[cached_value] = cached_hash_path
                    if is_field:
                        value.data = cached_value
                        return value
                    return cached_value

            if value_type == BINType.STRING:
                if (
                    _is_asset_string(raw)
                    and not self._skip_audio_reference(raw, skip_audio_files)
                ):
                    path_prefix = self._asset_prefixes.get(_relative_path(raw), prefix)
                    updated = bum_path(raw, path_prefix)
            else:
                path = self._resolve_path(raw, value_type, hashtables)
                if (
                    value_type == BINType.FILE
                    and path
                    and self._source_key(path) is None
                ):
                    # A dictionary may know a path that is not present in the
                    # selected source folders. Keep its original hash so it
                    # cannot become a dangling prefixed FILE reference.
                    path = None
                if (
                    path
                    and _is_repathable_path(path)
                    and not self._skip_audio_reference(path, skip_audio_files)
                ):
                    path_prefix = self._asset_prefixes.get(_relative_path(path), prefix)
                    bumped = bum_path(path, path_prefix)
                    if value_type == BINType.FILE or (
                        value_type == BINType.HASH and len(str(raw)) == 16
                    ):
                        updated = WADHasher.raw_to_hex(bumped)
                        file_hash_paths[updated] = bumped
                        hash_path = bumped
                    else:
                        updated = BINHasher.raw_to_hex(bumped.lower())
            if cache_key is not None and len(cache) < MAX_REPATH_CACHE_ENTRIES:
                cache[cache_key] = (updated, hash_path)
            if is_field:
                value.data = updated
                return value
            return updated

        if not _value_field(value):
            return value
        next_depth = depth + 1
        if value_type in (BINType.LIST, BINType.LIST2):
            value.data = [
                self._repath_typed_value(
                    item, value.value_type, prefix, hashtables,
                    file_hash_paths, next_depth,
                    skip_audio_files=skip_audio_files
                )
                for item in (value.data or ())
            ]
        elif value_type in (BINType.POINTER, BINType.EMBED):
            for nested_field in value.data or ():
                self._repath_field(
                    nested_field, prefix, hashtables, file_hash_paths,
                    next_depth, skip_audio_files=skip_audio_files
                )
        elif value_type == BINType.MAP:
            value.data = {
                self._repath_typed_value(
                    key, value.key_type, prefix, hashtables,
                    file_hash_paths, next_depth,
                    skip_audio_files=skip_audio_files
                ): self._repath_typed_value(
                    item, value.value_type, prefix, hashtables,
                    file_hash_paths, next_depth,
                    skip_audio_files=skip_audio_files
                )
                for key, item in (value.data or ()).items()
            }
        elif value_type == BINType.OPTION and value.data is not None:
            value.data = self._repath_typed_value(
                value.data, value.value_type, prefix, hashtables,
                file_hash_paths, next_depth,
                skip_audio_files=skip_audio_files
            )
        return value

    def _repath_field(self, field, prefix, hashtables, file_hash_paths,
                      depth=0, skip_audio_files=False):
        self._repath_typed_value(
            field, field.type, prefix, hashtables, file_hash_paths, depth,
            skip_audio_files=skip_audio_files
        )



    def _combine_linked(self, seed, linked_bins, bin_outputs, parsed_bins=None,
                        protected_bins=None, delete_linked_files=True):
        main_path = bin_outputs.get(seed)
        if not main_path or not os.path.isfile(_long_path(main_path)):
            return 0
        protected_bins = set(protected_bins or ())
        linked_keys = [
            key for key in flat_list_linked_bins(seed, linked_bins)
            if key not in protected_bins
        ]
        if not linked_keys:
            return 0
        main = (
            parsed_bins.get(seed)
            if parsed_bins is not None and seed in parsed_bins
            else _read_bin(main_path)
        )
        existing = {str(entry.hash).lower() for entry in (main.entries or ())}
        merged_relpaths = set()
        merged_count = 0
        for linked_key in linked_keys:
            linked_path = bin_outputs.get(linked_key)
            if not linked_path or not os.path.isfile(_long_path(linked_path)):
                continue
            try:
                linked = (
                    parsed_bins.get(linked_key)
                    if parsed_bins is not None and linked_key in parsed_bins
                    else _read_bin(linked_path)
                )
            except Exception as error:
                print(f"bumpath: Warning: Could not combine {linked_path}: {error}")
                continue
            for entry in linked.entries or ():
                entry_hash = str(entry.hash).lower()
                if entry_hash not in existing:
                    main.entries.append(entry)
                    existing.add(entry_hash)
            source = self.source_files.get(linked_key)
            if source:
                merged_relpaths.add(_relative_path(source[1]))
            if delete_linked_files:
                try:
                    os.remove(_long_path(linked_path))
                except OSError:
                    pass
            merged_count += 1

        main.links = [
            link for link in (main.links or ())
            if is_character_bin(link)
            or (
                _relative_path(link) not in merged_relpaths
                and _strip_prefix_segment(link) not in merged_relpaths
            )
        ]
        _write_bin(main, main_path)
        print(f"bumpath: Finish: Combined {merged_count} linked BINs into {main_path}.")
        return merged_count

    def _is_skin_bin(self, rel_path):
        stem = os.path.splitext(os.path.basename(rel_path))[0].lower()
        return re.fullmatch(r"skin[0-9]+", stem) is not None

    def _reachable_bin_keys(self, selected, bins, split_bins_by_seed=None):
        """Return source BINs reachable from selected roots after link edits."""
        split_bins_by_seed = split_bins_by_seed or {}
        queue = deque(selected)
        visited = set()
        while queue:
            key = queue.popleft()
            if key in visited or key not in bins:
                continue
            visited.add(key)
            bin_file = bins[key]
            links = list(bin_file.links or ())
            split_bin = split_bins_by_seed.get(key)
            if split_bin is not None:
                links.extend(split_bin.links or ())
            for link in links:
                if is_character_bin(link):
                    continue
                linked_key = self._source_key(link)
                if linked_key in bins and linked_key not in visited:
                    queue.append(linked_key)
        return visited

    def _repath_bin_contents(self, bin_file, hashtables, file_hash_paths,
                             skip_audio_files=False):
        """Repath asset references without changing BIN dependency link paths."""
        for entry in bin_file.entries or ():
            prefix = self._prefix_for_entry(entry.hash)
            for field in entry.data or ():
                self._repath_field(
                    field, prefix, hashtables, file_hash_paths, 0,
                    skip_audio_files=skip_audio_files
                )
        for patch in bin_file.patches or ():
            patch.data = self._repath_typed_value(
                patch.data, patch.type, self._prefix_for_entry("__patches__"),
                hashtables, file_hash_paths, 0,
                skip_audio_files=skip_audio_files
            )

    def _split_vfx_bin(self, bin_path, output_dir, bin_file=None,
                       linked_bin_files=None, write=True,
                       output_bin_objects=None,
                       protected_linked_bin_keys=None):
        if (
            write
            and bin_file is not None
            and not os.path.isfile(_long_path(bin_path))
        ):
            print(
                f"bumpath: Warning: Could not split VFX from {bin_path}: "
                "output BIN no longer exists."
            )
            return None
        try:
            if bin_file is None:
                bin_file = _read_bin(bin_path)
        except Exception as error:
            print(f"bumpath: Warning: Could not split VFX from {bin_path}: {error}")
            return None
        vfx_class = BINHasher.raw_to_hex("vfxsystemdefinitiondata")
        if bin_file.entries and all(
            str(entry.type).lower() == vfx_class.lower()
            for entry in bin_file.entries
        ):
            return None

        vfx_entries = []
        remaining = []
        for entry in bin_file.entries:
            if str(entry.type).lower() == vfx_class.lower():
                vfx_entries.append(entry)
            else:
                remaining.append(entry)
        if not vfx_entries:
            return None

        normalized = _normalize(bin_path)
        champ = None
        if "characters/" in normalized:
            parts = normalized.split("characters/", 1)[1].split("/")
            if parts and parts[0]:
                champ = parts[0]
        stem = os.path.splitext(os.path.basename(bin_path))[0].lower()
        if not self._is_skin_bin(stem + ".bin"):
            return None
        if champ:
            file_name = f"{champ}_vfx_{stem}.bin"
            link_name = f"{champ[:1].upper() + champ[1:]}_vfx_{stem}.bin"
        else:
            file_name = f"{stem}_vfx.bin"
            link_name = f"{stem[:1].upper() + stem[1:]}_vfx.bin"

        current = os.path.dirname(os.path.abspath(bin_path))
        data_root = None
        while current and current != os.path.dirname(current):
            if os.path.basename(current).lower() == "data":
                data_root = os.path.dirname(current)
                break
            current = os.path.dirname(current)
        if data_root is None:
            data_root = os.path.dirname(os.path.abspath(bin_path))
        data_dir = os.path.join(data_root, "data")
        new_bin_path = os.path.join(data_dir, file_name)
        linked_bin_files = linked_bin_files or {}
        protected_linked_bin_keys = set(protected_linked_bin_keys or ())

        # Follow the selected skin's linked-BIN graph in load order. Some skin
        # VFX is stored in companion BINs rather than in SkinN.bin itself.
        linked_order = []
        visited_linked = set()
        pending_links = list(reversed(bin_file.links or ()))
        while pending_links:
            link = pending_links.pop()
            if is_character_bin(link):
                continue
            linked_key = self._source_key(link)
            if (
                linked_key is None
                or linked_key in visited_linked
                or linked_key not in linked_bin_files
            ):
                continue
            linked_bin = linked_bin_files[linked_key]
            if linked_bin is bin_file:
                continue
            visited_linked.add(linked_key)
            linked_order.append(linked_key)
            pending_links.extend(reversed(linked_bin.links or ()))

        # Move VFX objects from every reachable linked BIN into this skin's
        # dedicated VFX BIN. Keep the other entries from those companion BINs
        # with the skin BIN so links such as mContextualActionData continue to
        # resolve without retaining an otherwise VFX-only dependency file.
        linked_vfx_keys = set()
        for linked_key in linked_order:
            if linked_key in protected_linked_bin_keys:
                continue
            linked_bin = linked_bin_files[linked_key]
            if any(
                str(entry.type).lower() == vfx_class.lower()
                for entry in (linked_bin.entries or ())
            ):
                linked_vfx_keys.add(linked_key)

        if not vfx_entries and not linked_vfx_keys:
            return None

        main_hashes = {
            str(getattr(entry, "hash", "")).lower()
            for entry in remaining
        }
        vfx_hashes = {
            str(getattr(entry, "hash", "")).lower()
            for entry in vfx_entries
        }
        original_link_lists = {
            key: list(linked_bin_files[key].links or ())
            for key in linked_order
        }

        for linked_key in linked_order:
            if linked_key not in linked_vfx_keys:
                continue
            linked_bin = linked_bin_files[linked_key]
            for entry in linked_bin.entries or ():
                entry_hash = str(getattr(entry, "hash", "")).lower()
                if str(entry.type).lower() == vfx_class.lower():
                    if entry_hash not in main_hashes and entry_hash not in vfx_hashes:
                        vfx_entries.append(entry)
                        vfx_hashes.add(entry_hash)
                elif entry_hash not in main_hashes and entry_hash not in vfx_hashes:
                    # Companion VFX BINs can also carry support objects such as
                    # TextureResource or ContextualActionData. Move them to the
                    # skin BIN rather than leaving the companion file linked.
                    remaining.append(entry)
                    main_hashes.add(entry_hash)
            linked_bin.entries = []

        # Removing a VFX-bearing companion BIN must not lose dependencies it
        # declared itself. Expand those links into each surviving parent in the
        # same order, recursively replacing other emptied VFX companion BINs.
        removable_linked_keys = {
            key for key in linked_vfx_keys
            if not (linked_bin_files[key].patches or ())
        }

        def expand_dependency_links(links, active=None):
            active = set(active or ())
            expanded = []
            seen_paths = set()
            for link in links or ():
                linked_key = self._source_key(link)
                if linked_key in removable_linked_keys:
                    if linked_key in active:
                        continue
                    nested = original_link_lists.get(
                        linked_key,
                        list(linked_bin_files[linked_key].links or ()),
                    )
                    replacements = expand_dependency_links(
                        nested, active | {linked_key}
                    )
                    for replacement in replacements:
                        replacement_key = _relative_path(replacement)
                        if replacement_key not in seen_paths:
                            seen_paths.add(replacement_key)
                            expanded.append(replacement)
                    continue
                normalized = _relative_path(link)
                if normalized not in seen_paths:
                    seen_paths.add(normalized)
                    expanded.append(link)
            return expanded

        bin_file.links = expand_dependency_links(bin_file.links)
        for linked_key in linked_order:
            if linked_key in removable_linked_keys:
                linked_bin_files[linked_key].links = []
            else:
                linked_bin_files[linked_key].links = expand_dependency_links(
                    original_link_lists.get(
                        linked_key, linked_bin_files[linked_key].links or ()
                    )
                )

        for linked_key in removable_linked_keys:
            linked_bin_files[linked_key].entries = []
            linked_bin_files[linked_key].links = []

        bin_file.entries = remaining
        new_bin = pyRitoFile.bin.BIN(
            signature="PROP", version=3, is_patch=False,
            links=[], entries=vfx_entries, patches=[]
        )
        link_string = "DATA/" + link_name
        if not any(link.lower() == link_string.lower() for link in bin_file.links):
            bin_file.links.append(link_string)

        if output_bin_objects is not None:
            output_bin_objects[new_bin_path] = new_bin
        if write:
            _write_bin(new_bin, new_bin_path)
            _write_bin(bin_file, bin_path)
            print(
                f"bumpath: Finish: Split {len(vfx_entries)} VFX entries "
                f"to {new_bin_path}."
            )
        return new_bin_path

    def bum(self, output_dir, ignore_missing=False, combine_linked=False,
            split_vfx=True, consolidate_assets=True, skip_audio_files=False,
            keep_hash_cache=False):
        """Write repathed BINs/assets while preserving each asset's relative hierarchy.

        consolidate_assets is retained as an ignored compatibility argument;
        assets are no longer moved into skin-specific folders.
        """
        with self._scan_lock:
            selected = [
                key for key, checked in self.source_bins.items()
                if checked and key in self.source_files
                and not is_character_bin(self.source_files[key][1])
            ]
            if not selected:
                raise Exception(
                    "bumpath: Error: No source BIN selected. Select at least one source BIN."
                )

            # Flush immediately so the GUI can show extraction has started even
            # while the hash tables and BIN dependency graph are loading.
            print("bumpath: Start: Extraction.", flush=True)
            output_dir = os.path.abspath(os.fspath(output_dir))
            hash_helper.Storage.read_all_hashes()
            self._resolved_path_cache = {}
            self._repath_value_cache = {}
            try:
                # Discover the selected linked-BIN graph iteratively. Every file is
                # parsed once in this pass, and the visited set prevents cycles.
                queue = deque(selected)
                visited = set()
                bins = {}
                links_of = {}
                while queue:
                    key = queue.popleft()
                    if key in visited:
                        continue
                    visited.add(key)
                    source = self.source_files.get(key)
                    if source is None:
                        continue
                    full_path, relative_path = source
                    try:
                        bin_file = _read_bin(full_path)
                    except Exception as error:
                        if key in selected:
                            raise Exception(
                                f"bumpath: Could not read selected BIN {relative_path}: {error}"
                            ) from error
                        print(
                            f"bumpath: Warning: Skipping unreadable linked BIN "
                            f"{relative_path}: {error}"
                        )
                        continue
                    bins[key] = bin_file
                    linked_keys = []
                    for link in bin_file.links or ():
                        if is_character_bin(link):
                            continue
                        linked_key = self._source_key(link)
                        if linked_key is not None:
                            linked_keys.append(linked_key)
                            if linked_key not in visited:
                                queue.append(linked_key)
                    links_of[key] = linked_keys

                # With the default non-combined workflow, split VFX in memory
                # before collecting references. This lets the dependency graph
                # discard BINs that are no longer linked by either resulting BIN.
                pre_split_vfx = bool(split_vfx and not combine_linked)
                split_bin_objects = {}
                split_bins_by_seed = {}
                split_linked_bin_files = dict(bins)
                shared_linked_bin_owners = {}
                shared_linked_bin_keys = set()
                if pre_split_vfx and len(selected) > 1:
                    for seed in selected:
                        owner_keys = self._reachable_bin_keys([seed], bins)
                        owner_keys.discard(seed)
                        for linked_key in owner_keys:
                            shared_linked_bin_owners.setdefault(
                                linked_key, set()
                            ).add(seed)
                    shared_linked_bin_keys = {
                        key for key, owners in shared_linked_bin_owners.items()
                        if len(owners) > 1
                    }

                if split_vfx:
                    # Character-root BINs remain outside the selected/exported
                    # dependency graph, but their entry hashes can satisfy LINK
                    # references shared by skin BINs.
                    for source_bin in bins.values():
                        for link in source_bin.links or ():
                            if not is_character_bin(link):
                                continue
                            linked_key = self._source_key(link)
                            if (
                                linked_key is None
                                or linked_key in split_linked_bin_files
                            ):
                                continue
                            linked_source = self.source_files.get(linked_key)
                            if linked_source is None:
                                continue
                            try:
                                split_linked_bin_files[linked_key] = _read_bin(
                                    linked_source[0]
                                )
                            except Exception:
                                # Keep unknown link targets conservative below.
                                pass

                if pre_split_vfx:
                    # Shared linked BINs are copied per selected skin root.
                    # This prevents one skin's VFX extraction from emptying a
                    # companion BIN before another selected skin can consume it.
                    split_link_templates = dict(split_linked_bin_files)
                    shared_linked_bin_states = {}
                    protected_root_keys = set(selected)

                    for seed in selected:
                        source = self.source_files.get(seed)
                        if not source or not self._is_skin_bin(source[1]):
                            continue

                        seed_reachable = self._reachable_bin_keys(
                            [seed], split_link_templates
                        )
                        seed_reachable.discard(seed)
                        seed_shared_keys = (
                            seed_reachable & shared_linked_bin_keys
                        )
                        seed_linked_files = dict(split_link_templates)
                        for linked_key in seed_shared_keys:
                            linked_bin = split_link_templates.get(linked_key)
                            if linked_bin is not None:
                                seed_linked_files[linked_key] = copy.deepcopy(
                                    linked_bin
                                )

                        main_path = _safe_join(
                            output_dir, _relative_path(source[1])
                        )
                        split_path = self._split_vfx_bin(
                            main_path,
                            output_dir,
                            bin_file=bins.get(seed),
                            linked_bin_files=seed_linked_files,
                            write=False,
                            output_bin_objects=split_bin_objects,
                            protected_linked_bin_keys=protected_root_keys,
                        )
                        if not split_path:
                            continue

                        split_bins_by_seed[seed] = split_bin_objects[split_path]
                        for linked_key in seed_shared_keys:
                            linked_copy = seed_linked_files.get(linked_key)
                            if linked_copy is None:
                                continue
                            shared_linked_bin_states.setdefault(
                                linked_key, []
                            ).append({
                                "links": list(linked_copy.links or ()),
                                "emptied": (
                                    not (linked_copy.entries or ())
                                    and not (linked_copy.patches or ())
                                ),
                            })

                    # Commit shared dependency link changes only after every
                    # selected owner has had an independent chance to extract
                    # its VFX. A shared BIN is emptied globally only when all
                    # selected roots that depend on it successfully consumed it.
                    for linked_key, owners in shared_linked_bin_owners.items():
                        states = shared_linked_bin_states.get(linked_key, ())
                        if len(states) != len(owners):
                            continue
                        linked_bin = bins.get(linked_key)
                        if linked_bin is None:
                            continue
                        merged_links = []
                        seen_links = set()
                        for state in states:
                            for link in state["links"]:
                                normalized = _relative_path(link)
                                if normalized not in seen_links:
                                    seen_links.add(normalized)
                                    merged_links.append(link)
                        linked_bin.links = merged_links
                        if all(state["emptied"] for state in states):
                            linked_bin.entries = []

                    if split_bins_by_seed:
                        original_bin_keys = set(bins)
                        reachable = self._reachable_bin_keys(
                            selected, bins, split_bins_by_seed
                        )
                        # Remove pruned BINs from an existing output directory
                        # too; otherwise a previous export can leave orphan
                        # companion BINs behind even though this run no longer
                        # writes them.
                        for stale_key in original_bin_keys - reachable:
                            stale_source = self.source_files.get(stale_key)
                            if stale_source is None:
                                continue
                            stale_output = _safe_join(
                                output_dir, _relative_path(stale_source[1])
                            )
                            try:
                                os.remove(_long_path(stale_output))
                            except OSError:
                                pass
                        bins = {
                            key: bin_file for key, bin_file in bins.items()
                            if key in reachable
                        }
                        # Rebuild the dependency lookup after stale links have
                        # been removed from the selected skin BINs.
                        links_of = {}
                        for key, bin_file in bins.items():
                            linked_keys = []
                            for link in bin_file.links or ():
                                if is_character_bin(link):
                                    continue
                                linked_key = self._source_key(link)
                                if linked_key in bins:
                                    linked_keys.append(linked_key)
                            links_of[key] = linked_keys

                # Collect every referenced payload before writing. This lets
                # missing-file validation stop the operation before partial output.
                references = set()
                for bin_file in bins.values():
                    references.update(
                        self._collect_references_for_bin(
                            bin_file, hash_helper.Storage.hashtables,
                            skip_audio_files=skip_audio_files
                        )
                    )
                for split_bin in split_bin_objects.values():
                    references.update(
                        self._collect_references_for_bin(
                            split_bin, hash_helper.Storage.hashtables,
                            skip_audio_files=skip_audio_files
                        )
                    )

                asset_prefixes = self._build_asset_prefix_map(references)
                self._asset_prefixes = asset_prefixes
                references = {
                    (path, asset_prefixes.get(_relative_path(path), self.default_prefix))
                    for path, _prefix in references
                }

                missing = []
                for path, entry_prefix in references:
                    if (
                        self._source_key(path) is None
                        and not _is_optional_audio_file(path)
                    ):
                        missing.append(path)
                if missing and not ignore_missing:
                    preview = "\n".join(f"  - {path}" for path in sorted(set(missing))[:30])
                    more = len(set(missing)) - 30
                    if more > 0:
                        preview += f"\n  ... and {more} more"
                    raise Exception(
                        "bumpath: Error: Referenced files are missing from Source Folders:\n"
                        + preview
                    )

                os.makedirs(_long_path(output_dir), exist_ok=True)
                bin_outputs = {}
                key_to_rel = {}
                file_hash_paths = {}
                result = {
                    "bins_processed": 0,
                    "assets_copied": 0,
                    "missing": len(set(missing)),
                    "combined": 0,
                    "vfx_split": len(split_bins_by_seed),
                    "assets_consolidated": 0,
                }

                for key, bin_file in bins.items():
                    source = self.source_files[key]
                    relative_path = source[1]
                    # BIN.links are dependency paths, not asset paths. Keep
                    # them verbatim; only values inside the BIN are repathed.
                    self._repath_bin_contents(
                        bin_file, hash_helper.Storage.hashtables,
                        file_hash_paths, skip_audio_files=skip_audio_files
                    )

                    output_path = _safe_join(output_dir, _relative_path(relative_path))
                    _write_bin(bin_file, output_path)
                    bin_outputs[key] = output_path
                    key_to_rel[key] = _relative_path(relative_path)
                    result["bins_processed"] += 1

                if result["bins_processed"]:
                    print(
                        f"bumpath: Finish: Repath {result['bins_processed']} BINs."
                    )

                # Write the VFX-only BINs after applying the same asset
                # transformations as the remaining skin BIN entries.
                for split_path, split_bin in split_bin_objects.items():
                    self._repath_bin_contents(
                        split_bin, hash_helper.Storage.hashtables,
                        file_hash_paths, skip_audio_files=skip_audio_files
                    )
                    _write_bin(split_bin, split_path)
                    print(f"bumpath: Finish: Write VFX BIN {split_path}")

                # Copy every referenced file to its prefixed relative path.
                copied = set()
                created_copy_dirs = set()
                for asset, asset_prefix in sorted(references, key=lambda item: (item[0].lower(), item[1])):
                    source_key = self._source_key(asset)
                    if source_key is None:
                        continue
                    source_file = self.source_files[source_key][0]
                    output_rel = _relative_path(bum_path(asset, asset_prefix))
                    if output_rel in copied:
                        continue
                    copied.add(output_rel)
                    destination = _safe_join(output_dir, output_rel)
                    _copy_file(
                        source_file, destination, created_dirs=created_copy_dirs
                    )
                    result["assets_copied"] += 1

                if skip_audio_files:
                    preserved_audio = self._copy_unchanged_audio_files(
                        output_dir, created_dirs=created_copy_dirs
                    )
                    result["assets_copied"] += preserved_audio
                    if preserved_audio:
                        print(
                            f"bumpath: Finish: Preserved {preserved_audio} audio files "
                            "at their original paths."
                        )

                if result["assets_copied"]:
                    print(
                        f"bumpath: Finish: Copy {result['assets_copied']} assets."
                    )

                if combine_linked:
                    selected_roots = set(selected)
                    combined_linked_keys = set()
                    for seed in selected:
                        combined_linked_keys.update(
                            key for key in flat_list_linked_bins(seed, links_of)
                            if key not in selected_roots
                        )
                        result["combined"] += self._combine_linked(
                            seed,
                            links_of,
                            bin_outputs,
                            parsed_bins=bins,
                            protected_bins=selected_roots,
                            delete_linked_files=False,
                        )
                    # Shared linked BINs must remain on disk until every
                    # selected root has merged their entries. Delete once all
                    # roots have consumed the shared parsed objects.
                    for linked_key in combined_linked_keys:
                        linked_path = bin_outputs.get(linked_key)
                        if not linked_path:
                            continue
                        try:
                            os.remove(_long_path(linked_path))
                        except OSError:
                            pass

                split_outputs = {}
                if split_vfx and not pre_split_vfx:
                    late_split_bins = {}
                    late_split_bins_by_seed = {}
                    for seed in selected:
                        source = self.source_files.get(seed)
                        if not source or not self._is_skin_bin(source[1]):
                            continue
                        main_path = bin_outputs.get(seed)
                        if not main_path:
                            continue
                        split_path = self._split_vfx_bin(
                            main_path,
                            output_dir,
                            bin_file=bins.get(seed),
                            linked_bin_files=split_linked_bin_files,
                            output_bin_objects=late_split_bins,
                        )
                        if split_path:
                            split_outputs[seed] = split_path
                            late_split_bins_by_seed[seed] = late_split_bins[split_path]
                            result["vfx_split"] += 1

                    if late_split_bins_by_seed:
                        reachable = self._reachable_bin_keys(
                            selected, bins, late_split_bins_by_seed
                        )
                        for key, output_path in list(bin_outputs.items()):
                            if key in reachable:
                                continue
                            try:
                                os.remove(_long_path(output_path))
                            except OSError:
                                pass
                            bin_outputs.pop(key, None)

                # binToPY reads files.txt as a plain path list. Include every
                # file now present under assets/ and data/. The manifest walk
                # also removes empty folders left after linked BIN combining.
                manifest_count = self._write_files_manifest(output_dir)
                print(
                    f"bumpath: Finish: Write {manifest_count} paths to "
                    f"{os.path.join(output_dir, 'files.txt')}."
                )

                print(
                    "bumpath: Finish: "
                    f"{result['bins_processed']} BINs, "
                    f"{result['assets_copied']} assets, "
                    f"{result['combined']} linked BINs combined, "
                    f"{result['vfx_split']} VFX splits."
                )
                return result
            finally:
                self._asset_prefixes = {}
                self._resolved_path_cache = None
                self._repath_value_cache = None
                if not keep_hash_cache:
                    hash_helper.Storage.free_all_hashes()
