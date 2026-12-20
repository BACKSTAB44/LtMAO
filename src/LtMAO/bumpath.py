"""Repath BIN asset references and their source files.

The Qt frontend keeps LtMAO's existing workflow.  This module provides the
Bumpath engine: source indexing, cached/cycle-safe dependency scanning,
string and hashed-reference repathing, linked BIN combining, VFX splitting,
and protected VFX-asset consolidation.
"""
from LtMAO import lepath, pyRitoFile, hash_helper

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
CONSOLIDATABLE_EXTS = (".tex", ".dds", ".png", ".jpg", ".scb", ".sco")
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


def _is_consolidatable_asset(value):
    if not isinstance(value, str):
        return False
    lower = _normalize(value)
    return (
        ("assets/" in lower)
        and lower.endswith(CONSOLIDATABLE_EXTS)
    )


def _hash_text(value):
    return isinstance(value, str) and len(value) in (8, 16) and all(
        char in "0123456789abcdefABCDEF" for char in value
    )


def _resolve_hashed_path(value, value_type, hashtables, custom_file_paths=None):
    """Resolve a typed BIN path hash to its original path when known."""
    if not _hash_text(value):
        return None
    custom_file_paths = custom_file_paths or {}
    key = value.lower()
    if value_type == BINType.FILE:
        if key in custom_file_paths:
            return custom_file_paths[key]
        resolved = WADHasher.hex_to_raw(hashtables, key)
    elif value_type in (BINType.HASH, BINType.LINK):
        resolved = BINHasher.hex_to_raw(hashtables, key)
    else:
        return None
    if not isinstance(resolved, str) or _hash_text(resolved):
        return None
    return resolved


def _value_field(value):
    """Nested complex values are represented by BINField instances."""
    return isinstance(value, pyRitoFile.bin.BINField)


def _walk_typed_paths(value, value_type, hashtables, output, depth=0,
                      custom_file_paths=None):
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
                raw, value_type, hashtables, custom_file_paths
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
                custom_file_paths
            )
    elif value_type in (BINType.POINTER, BINType.EMBED):
        for nested_field in value.data or ():
            _walk_typed_paths(
                nested_field, nested_field.type, hashtables, output,
                next_depth, custom_file_paths
            )
    elif value_type == BINType.MAP:
        for key, item in (value.data or {}).items():
            _walk_typed_paths(
                key, value.key_type, hashtables, output, next_depth,
                custom_file_paths
            )
            _walk_typed_paths(
                item, value.value_type, hashtables, output, next_depth,
                custom_file_paths
            )
    elif value_type == BINType.OPTION and value.data is not None:
        _walk_typed_paths(
            value.data, value.value_type, hashtables, output, next_depth,
            custom_file_paths
        )


def _walk_field_paths(field, hashtables, output, depth=0, custom_file_paths=None):
    _walk_typed_paths(
        field, field.type, hashtables, output, depth, custom_file_paths
    )

def _collect_bin_paths(bin_file, hashtables, custom_file_paths=None):
    paths = []
    for entry in bin_file.entries or ():
        for field in entry.data or ():
            _walk_field_paths(field, hashtables, paths, 0, custom_file_paths)
    for patch in bin_file.patches or ():
        _walk_typed_paths(
            patch.data, patch.type, hashtables, paths, 0, custom_file_paths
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
        _long_path(path), skip_ambiguous_entries=True
    )


def _write_bin(bin_file, path):
    parent = os.path.dirname(os.fspath(path))
    if parent:
        os.makedirs(_long_path(parent), exist_ok=True)
    bin_file.write(_long_path(path))


def _copy_file(source, destination):
    os.makedirs(_long_path(os.path.dirname(destination)), exist_ok=True)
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
        self.source_bins = {}
        self.scanned_tree = {}
        self.entry_prefix = {}
        self.entry_name = {}
        self.linked_bins = {}

        self._relative_files = {}
        self._custom_file_paths = {}
        self._scan_cache = {}
        self._scan_lock = threading.RLock()

    def reset(self):
        with self._scan_lock:
            self.source_dirs = []
            self.source_files = {}
            self.source_bins = {}
            self.scanned_tree = {}
            self.entry_prefix = {}
            self.entry_name = {}
            self.linked_bins = {}
            self._relative_files = {}
            self._custom_file_paths = {}
            self._scan_cache = {}

    def _index_source_file(self, full_path, relative_path):
        relative_path = _relative_path(relative_path)
        key = unify_path(relative_path)
        if key not in self.source_files:
            self.source_files[key] = (full_path, relative_path)
        self._relative_files.setdefault(relative_path, key)
        if relative_path.endswith(".bin") and not is_character_bin(relative_path):
            self.source_bins.setdefault(key, False)

    def _load_custom_file_paths(self, source_dir):
        files_txt = os.path.join(source_dir, "files.txt")
        try:
            with open(_long_path(files_txt), "r", encoding="utf-8-sig") as handle:
                for line in handle:
                    path = line.strip().replace("\\", "/")
                    if path and not path.startswith("#"):
                        self._custom_file_paths[
                            WADHasher.raw_to_hex(path).lower()
                        ] = path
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
                for full_file in lepath.walk(source_dir, lambda filename: True, topdown=False):
                    short_file = lepath.rel(full_file, source_dir)
                    self._index_source_file(full_file, short_file)
                self._load_hashed_files_map(source_dir)
                self._load_custom_file_paths(source_dir)
            # A new folder can satisfy old links or replace an index alias.
            # Rebuild only metadata; the next scan will parse the new graph once.
            self._scan_cache.clear()
            self.scanned_tree = {}

    def _source_key(self, path):
        normalized = _relative_path(path)
        key = self._relative_files.get(normalized)
        if key is not None:
            return key
        key = unify_path(normalized)
        if key in self.source_files:
            return key
        return None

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

    def _cached_scan_metadata(self, unify_file):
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

        bin_file = _read_bin(full_path)
        links = list(bin_file.links or ())
        entries = []
        for entry in bin_file.entries or ():
            entry_hash = str(entry.hash)
            entry_name = BINHasher.hex_to_raw(
                hash_helper.Storage.hashtables, entry_hash
            )
            refs = []
            seen_refs = set()
            for field in entry.data or ():
                found = []
                _walk_field_paths(
                    field, hash_helper.Storage.hashtables, found, 0,
                    self._custom_file_paths
                )
                for path, kind in found:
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

        # PTCH records belong to the BIN, not to each object entry.
        patch_refs = {}
        for patch in bin_file.patches or ():
            found = []
            _walk_typed_paths(
                patch.data, patch.type, hash_helper.Storage.hashtables,
                found, 0, self._custom_file_paths
            )
            for path, kind in found:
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

    def scan(self, selected_bins=None):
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

            needs_hashes = self._scan_requires_hashes(selected)
            if needs_hashes:
                hash_helper.Storage.read_all_hashes()
            try:
                queue = deque(selected)
                visited = set()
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
                        metadata = self._cached_scan_metadata(unify_file)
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
                            "Uneditable" if entry_hash == "__patches__" else "bum"
                        )
                        entry_refs = self.scanned_tree.setdefault(entry_hash, {})
                        for path in item["references"]:
                            key = self._source_key(path)
                            unify_ref = key or unify_path(path)
                            entry_refs[unify_ref] = (key is not None, path)

                self.scanned_tree = dict(sorted(
                    self.scanned_tree.items(),
                    key=lambda item: self.entry_name.get(item[0], item[0])
                ))
                return self.scanned_tree
            finally:
                if needs_hashes:
                    hash_helper.Storage.free_all_hashes()

    def _resolve_path(self, value, value_type, hashtables):
        return _resolve_hashed_path(
            value, value_type, hashtables, self._custom_file_paths
        )

    def _skip_audio_reference(self, path, skip_audio_files=False):
        if not _is_audio_file(path):
            return False
        # Explicit opt-out always preserves the original reference. Missing
        # BNK/WPK payloads are also left alone so the base-game asset can still
        # resolve instead of pointing at a copied file that does not exist.
        if skip_audio_files:
            return True
        return _is_optional_audio_file(path) and self._source_key(path) is None

    def _collect_references_for_bin(self, bin_file, hashtables,
                                    skip_audio_files=False):
        references = set()
        for entry in bin_file.entries or ():
            prefix = self.entry_prefix.get(entry.hash, "bum")
            for field in entry.data or ():
                found = []
                _walk_field_paths(
                    field, hashtables, found, 0, self._custom_file_paths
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
                self._custom_file_paths
            )
            for path, kind in found:
                if self._skip_audio_reference(path, skip_audio_files):
                    continue
                if _is_copyable_asset(path):
                    references.add((path, "bum"))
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
            if value_type == BINType.STRING:
                if (
                    _is_asset_string(raw)
                    and not self._skip_audio_reference(raw, skip_audio_files)
                ):
                    updated = bum_path(raw, prefix)
            else:
                path = self._resolve_path(raw, value_type, hashtables)
                if (
                    path
                    and _is_repathable_path(path)
                    and not self._skip_audio_reference(path, skip_audio_files)
                ):
                    bumped = bum_path(path, prefix)
                    if value_type == BINType.FILE or (
                        value_type == BINType.HASH and len(str(raw)) == 16
                    ):
                        updated = WADHasher.raw_to_hex(bumped)
                        file_hash_paths[updated] = bumped
                    else:
                        updated = BINHasher.raw_to_hex(bumped.lower())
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



    def _combine_linked(self, seed, linked_bins, bin_outputs):
        main_path = bin_outputs.get(seed)
        if not main_path or not os.path.isfile(_long_path(main_path)):
            return 0
        linked_keys = flat_list_linked_bins(seed, linked_bins)
        if not linked_keys:
            return 0
        main = _read_bin(main_path)
        existing = {str(entry.hash).lower() for entry in (main.entries or ())}
        merged_relpaths = set()
        merged_count = 0
        for linked_key in linked_keys:
            linked_path = bin_outputs.get(linked_key)
            if not linked_path or not os.path.isfile(_long_path(linked_path)):
                continue
            try:
                linked = _read_bin(linked_path)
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

    def _split_vfx_bin(self, bin_path, output_dir):
        try:
            bin_file = _read_bin(bin_path)
        except Exception as error:
            print(f"bumpath: Warning: Could not split VFX from {bin_path}: {error}")
            return None
        if not bin_file.entries:
            return None
        vfx_class = BINHasher.raw_to_hex("vfxsystemdefinitiondata")
        if all(str(entry.type).lower() == vfx_class.lower() for entry in bin_file.entries):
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
        new_bin = pyRitoFile.bin.BIN(
            signature="PROP", version=3, is_patch=False,
            links=[], entries=vfx_entries, patches=[]
        )
        _write_bin(new_bin, new_bin_path)

        bin_file.entries = remaining
        bin_file.links = list(bin_file.links or ())
        link_string = "DATA/" + link_name
        if not any(link.lower() == link_string.lower() for link in bin_file.links):
            bin_file.links.append(link_string)
        _write_bin(bin_file, bin_path)
        print(f"bumpath: Finish: Split {len(vfx_entries)} VFX entries to {new_bin_path}.")
        return new_bin_path

    def _walk_string_paths(self, value, value_type, output, depth=0):
        if depth >= MAX_VALUE_DEPTH:
            return
        if value_type == BINType.STRING:
            raw = value.data if _value_field(value) else value
            if _is_consolidatable_asset(raw):
                output.append(raw)
            return
        if not _value_field(value):
            return
        next_depth = depth + 1
        if value_type in (BINType.LIST, BINType.LIST2):
            for item in value.data or ():
                self._walk_string_paths(
                    item, value.value_type, output, next_depth
                )
        elif value_type in (BINType.POINTER, BINType.EMBED):
            for nested_field in value.data or ():
                self._walk_string_paths(
                    nested_field, nested_field.type, output, next_depth
                )
        elif value_type == BINType.MAP:
            for key, item in (value.data or {}).items():
                self._walk_string_paths(
                    key, value.key_type, output, next_depth
                )
                self._walk_string_paths(
                    item, value.value_type, output, next_depth
                )
        elif value_type == BINType.OPTION and value.data is not None:
            self._walk_string_paths(
                value.data, value.value_type, output, next_depth
            )

    def _walk_file_paths(self, value, value_type, hashtables, output, depth=0,
                         file_hash_paths=None):
        if depth >= MAX_VALUE_DEPTH:
            return
        if value_type == BINType.FILE:
            raw = value.data if _value_field(value) else value
            path = self._resolve_path(raw, BINType.FILE, hashtables)
            if path and _is_consolidatable_asset(path):
                output.append(path)
            elif file_hash_paths and isinstance(raw, str):
                path = file_hash_paths.get(raw.lower())
                if path and _is_consolidatable_asset(path):
                    output.append(path)
            return
        if not _value_field(value):
            return
        next_depth = depth + 1
        if value_type in (BINType.LIST, BINType.LIST2):
            for item in value.data or ():
                self._walk_file_paths(
                    item, value.value_type, hashtables, output,
                    next_depth, file_hash_paths
                )
        elif value_type in (BINType.POINTER, BINType.EMBED):
            for nested_field in value.data or ():
                self._walk_file_paths(
                    nested_field, nested_field.type, hashtables, output,
                    next_depth, file_hash_paths
                )
        elif value_type == BINType.MAP:
            for key, item in (value.data or {}).items():
                self._walk_file_paths(
                    key, value.key_type, hashtables, output,
                    next_depth, file_hash_paths
                )
                self._walk_file_paths(
                    item, value.value_type, hashtables, output,
                    next_depth, file_hash_paths
                )
        elif value_type == BINType.OPTION and value.data is not None:
            self._walk_file_paths(
                value.data, value.value_type, hashtables, output,
                next_depth, file_hash_paths
            )

    def _rewrite_string_paths(self, value, value_type, path_map, depth=0,
                              changed=None):
        """Rewrite String leaves while preserving typed nested BINField objects."""
        if changed is None:
            changed = [False]
        if depth >= MAX_VALUE_DEPTH:
            return value
        if value_type == BINType.STRING:
            is_field = _value_field(value)
            raw = value.data if is_field else value
            replacement = path_map.get(str(raw).lower())
            if replacement is not None and replacement != raw:
                changed[0] = True
                if is_field:
                    value.data = replacement
                    return value
                return replacement
            return value
        if not _value_field(value):
            return value

        next_depth = depth + 1
        if value_type in (BINType.LIST, BINType.LIST2):
            value.data = [
                self._rewrite_string_paths(
                    item, value.value_type, path_map, next_depth, changed
                )
                for item in (value.data or ())
            ]
        elif value_type in (BINType.POINTER, BINType.EMBED):
            for nested_field in value.data or ():
                nested_field.data = self._rewrite_string_paths(
                    nested_field, nested_field.type, path_map,
                    next_depth, changed
                ).data
        elif value_type == BINType.MAP:
            value.data = {
                self._rewrite_string_paths(
                    key, value.key_type, path_map, next_depth, changed
                ): self._rewrite_string_paths(
                    item, value.value_type, path_map, next_depth, changed
                )
                for key, item in (value.data or {}).items()
            }
        elif value_type == BINType.OPTION and value.data is not None:
            value.data = self._rewrite_string_paths(
                value.data, value.value_type, path_map, next_depth, changed
            )
        return value

    def _consolidate_vfx_bin(self, bin_path, output_dir, prefix, champ,
                             skin_num, shared_assets, protected_global,
                             hashtables, file_hash_paths):
        try:
            bin_file = _read_bin(bin_path)
        except Exception as error:
            print(f"bumpath: Warning: Could not consolidate {bin_path}: {error}")
            return 0
        vfx_class = BINHasher.raw_to_hex("vfxsystemdefinitiondata")
        vfx_references = []
        protected_local = set()

        for entry in bin_file.entries or ():
            is_vfx = str(entry.type).lower() == vfx_class.lower()
            for field in entry.data or ():
                strings = []
                self._walk_string_paths(field, field.type, strings)
                if is_vfx:
                    vfx_references.extend(strings)
                else:
                    protected_local.update(path.lower() for path in strings)
                file_refs = []
                self._walk_file_paths(
                    field, field.type, hashtables, file_refs, 0,
                    file_hash_paths
                )
                protected_local.update(path.lower() for path in file_refs)

        unique_refs = []
        seen = set()
        skipped_shared = 0
        for original in vfx_references:
            lower = original.lower()
            if lower in seen:
                continue
            seen.add(lower)
            if lower in protected_local or lower in protected_global:
                skipped_shared += 1
                continue
            unique_refs.append(original)
        if not unique_refs:
            return 0

        folder = f"skin{skin_num}_{champ.lower()}_particles"
        folder_segments = f"{prefix}/{folder}" if prefix else folder
        used_names = set()
        path_map = {}
        for original in unique_refs:
            lower = original.lower()
            if lower in shared_assets:
                path_map[lower] = shared_assets[lower]
                continue
            normalized = original.replace("\\", "/")
            basename = normalized.rsplit("/", 1)[-1]
            candidate = basename
            stem, extension = os.path.splitext(basename)
            counter = 2
            while candidate.lower() in used_names:
                candidate = f"{stem}_{counter}{extension}"
                counter += 1
            used_names.add(candidate.lower())
            segments = [part for part in normalized.split("/") if part]
            asset_index = next(
                (i for i, part in enumerate(segments)
                 if part.lower() == "assets"),
                None
            )
            if asset_index is None:
                continue
            assets_literal = segments[asset_index]
            new_path = f"{assets_literal}/{folder_segments}/{candidate}"
            path_map[lower] = new_path

        rewrite_map = {}
        moved = 0
        for old_lower, new_path in path_map.items():
            try:
                source = _safe_join(output_dir, old_lower)
                destination = _safe_join(output_dir, new_path.lower())
            except ValueError:
                continue
            if os.path.abspath(source) == os.path.abspath(destination):
                continue
            if not os.path.exists(_long_path(source)):
                if os.path.exists(_long_path(destination)):
                    rewrite_map[old_lower] = new_path
                continue
            if os.path.exists(_long_path(destination)):
                try:
                    os.remove(_long_path(source))
                except OSError:
                    pass
                success = True
            else:
                try:
                    _move_file(source, destination)
                    success = True
                except OSError as error:
                    print(f"bumpath: Warning: Could not move {source}: {error}")
                    success = False
            if success:
                rewrite_map[old_lower] = new_path
                shared_assets[old_lower] = new_path
                moved += 1

        touched = [False]
        for entry in bin_file.entries or ():
            if str(entry.type).lower() != vfx_class.lower():
                continue
            for field in entry.data or ():
                self._rewrite_string_paths(
                    field, field.type, rewrite_map, changed=touched
                )
        if touched[0]:
            _write_bin(bin_file, bin_path)
        if skipped_shared:
            print(
                f"bumpath: Kept {skipped_shared} shared VFX asset references in place."
            )
        return moved

    def bum(self, output_dir, ignore_missing=False, combine_linked=False,
            split_vfx=True, consolidate_assets=True, skip_audio_files=False):
        """Write a repathed copy of the selected source BINs and their assets."""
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

            output_dir = os.path.abspath(os.fspath(output_dir))
            hash_helper.Storage.read_all_hashes()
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

                # Collect every referenced payload before writing. This lets
                # missing-file validation stop the operation before partial output.
                references = set()
                for key, bin_file in bins.items():
                    references.update(
                        self._collect_references_for_bin(
                            bin_file, hash_helper.Storage.hashtables,
                            skip_audio_files=skip_audio_files
                        )
                    )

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
                    "vfx_split": 0,
                    "assets_consolidated": 0,
                }

                for key, bin_file in bins.items():
                    source = self.source_files[key]
                    relative_path = source[1]
                    # Linked paths are repathed just like string references, but
                    # champion-root links remain untouched.
                    for index, link in enumerate(bin_file.links or ()):
                        if (
                            not is_character_bin(link)
                            and _is_repathable_path(link)
                            and not self._skip_audio_reference(link, skip_audio_files)
                        ):
                            bin_file.links[index] = bum_path(link, "bum")
                    for entry in bin_file.entries or ():
                        prefix = self.entry_prefix.get(entry.hash, "bum")
                        for field in entry.data or ():
                            self._repath_field(
                                field, prefix, hash_helper.Storage.hashtables,
                                file_hash_paths, 0,
                                skip_audio_files=skip_audio_files
                            )
                    for patch in bin_file.patches or ():
                        patch.data = self._repath_typed_value(
                            patch.data, patch.type, "bum",
                            hash_helper.Storage.hashtables, file_hash_paths, 0,
                            skip_audio_files=skip_audio_files
                        )

                    output_path = _safe_join(output_dir, _relative_path(relative_path))
                    _write_bin(bin_file, output_path)
                    bin_outputs[key] = output_path
                    key_to_rel[key] = _relative_path(relative_path)
                    result["bins_processed"] += 1
                    print(f"bumpath: Finish: Repath BIN {output_path}")

                # Copy every referenced file to its prefixed relative path.
                copied = set()
                for asset, asset_prefix in sorted(references, key=lambda item: (item[0].lower(), item[1])):
                    source_key = self._source_key(asset)
                    if source_key is None:
                        continue
                    source_file = self.source_files[source_key][0]
                    output_rel = _relative_path(bum_path(asset, asset_prefix))
                    destination = _safe_join(output_dir, output_rel)
                    if output_rel in copied:
                        continue
                    copied.add(output_rel)
                    _copy_file(source_file, destination)
                    result["assets_copied"] += 1
                    print(f"bumpath: Finish: Copy {destination}")

                if combine_linked:
                    for seed in selected:
                        result["combined"] += self._combine_linked(
                            seed, links_of, bin_outputs
                        )

                split_outputs = {}
                if split_vfx:
                    for seed in selected:
                        source = self.source_files.get(seed)
                        if not source or not self._is_skin_bin(source[1]):
                            continue
                        main_path = bin_outputs.get(seed)
                        if not main_path:
                            continue
                        split_path = self._split_vfx_bin(main_path, output_dir)
                        if split_path:
                            split_outputs[seed] = split_path
                            result["vfx_split"] += 1

                if consolidate_assets:
                    protected_global = set()
                    all_output_bins = [
                        path for path in list(bin_outputs.values()) + list(split_outputs.values())
                        if os.path.isfile(_long_path(path))
                    ]
                    for path in all_output_bins:
                        try:
                            output_bin = _read_bin(path)
                        except Exception:
                            continue
                        for entry in output_bin.entries or ():
                            is_vfx = (
                                str(entry.type).lower()
                                == BINHasher.raw_to_hex("vfxsystemdefinitiondata").lower()
                            )
                            for field in entry.data or ():
                                strings = []
                                self._walk_string_paths(
                                    field, field.type, strings
                                )
                                if not is_vfx:
                                    protected_global.update(
                                        item.lower() for item in strings
                                    )
                                file_refs = []
                                self._walk_file_paths(
                                    field, field.type,
                                    hash_helper.Storage.hashtables, file_refs, 0,
                                    file_hash_paths
                                )
                                protected_global.update(
                                    item.lower() for item in file_refs
                                )

                    shared_assets = {}
                    for seed in selected:
                        source = self.source_files.get(seed)
                        if not source:
                            continue
                        normalized = _normalize(source[1])
                        if "characters/" not in normalized:
                            continue
                        champ = normalized.split("characters/", 1)[1].split("/", 1)[0]
                        stem = os.path.splitext(os.path.basename(source[1]))[0]
                        skin_match = re.fullmatch(r"skin([0-9]+)", stem, re.IGNORECASE)
                        if not champ or not skin_match:
                            continue
                        targets = []
                        if seed in bin_outputs:
                            targets.append(bin_outputs[seed])
                        if seed in split_outputs:
                            targets.append(split_outputs[seed])
                        for target in targets:
                            result["assets_consolidated"] += self._consolidate_vfx_bin(
                                target, output_dir, "bum", champ,
                                int(skin_match.group(1)), shared_assets,
                                protected_global, hash_helper.Storage.hashtables,
                                file_hash_paths
                            )

                # Keep the File(xxh64) paths resolvable for downstream tools.
                if file_hash_paths:
                    files_txt = os.path.join(output_dir, "files.txt")
                    with open(_long_path(files_txt), "w", encoding="utf-8", newline="\n") as handle:
                        handle.write("\n".join(sorted(set(file_hash_paths.values()))))

                # Remove empty folders left after combining linked BINs.
                for root, dirs, files in os.walk(_long_path(output_dir), topdown=False):
                    for directory in dirs:
                        child = os.path.join(root, directory)
                        try:
                            if not os.listdir(_long_path(child)):
                                os.rmdir(_long_path(child))
                        except OSError:
                            pass

                print(
                    "bumpath: Finish: "
                    f"{result['bins_processed']} BINs, "
                    f"{result['assets_copied']} assets, "
                    f"{result['combined']} linked BINs combined, "
                    f"{result['vfx_split']} VFX splits, "
                    f"{result['assets_consolidated']} VFX assets consolidated."
                )
                return result
            finally:
                hash_helper.Storage.free_all_hashes()
