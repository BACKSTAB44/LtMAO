"""Repath BIN asset references and their source files.

The Qt frontend keeps LtMAO's existing workflow.  This module provides the
Bumpath engine: source indexing, cached/cycle-safe dependency scanning,
string and hashed-reference repathing, linked BIN combining, VFX splitting,
and preserving shared asset paths across linked BINs.
"""
from LtMAO import pyRitoFile, hash_helper
from LtMAO.pyRitoFile import bin_fast

import json
import os
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import re
import shutil
import threading


BINType = pyRitoFile.bin.BINType
BINHasher = pyRitoFile.bin.BINHasher
WADHasher = pyRitoFile.wad.WADHasher
MAX_VALUE_DEPTH = 64
DEFAULT_PREFIX = "bum"
# Windows spends a long time on every new file (antivirus included), which
# several copies at once overlap. Elsewhere it only adds overhead.
COPY_THREADS = 4 if os.name == "nt" else 1
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_PATH_SCALARS = (BINType.STRING, BINType.FILE, BINType.HASH, BINType.LINK)
_PATH_TYPES = _PATH_SCALARS + (
    BINType.POINTER, BINType.EMBED, BINType.LIST, BINType.LIST2,
    BINType.MAP, BINType.OPTION,
)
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


def _is_root_data_path(value):
    """True for files anywhere inside the mod's root DATA directory tree."""
    parts = _relative_path(value).split("/")
    return len(parts) > 1 and parts[0] == "data"


def _is_root_champion_bin(value):
    """True for DATA/Characters/<Champion>/<Champion>.bin only."""
    parts = _relative_path(value).split("/")
    return (
        len(parts) == 4
        and parts[0] == "data"
        and parts[1] == "characters"
        and parts[2] == os.path.splitext(parts[3])[0]
        and parts[3].endswith(".bin")
    )


def _is_root_cleanup_candidate(value):
    """True for unexported root helper files and root-level hashed payloads."""
    normalized = _relative_path(value)
    if "/" in normalized:
        return False
    if os.path.splitext(normalized)[1].lower() in (
        ".bin", ".py", ".json"
    ):
        return True
    # Hashed WAD payloads dumped at the source root (for example, *.tex)
    # are only retained when selected BINs actually reference them.
    return _is_hashed_non_bin_path(normalized)


def _asset_skin_identity(value):
    """Return (champion, skin index) for source or Bumpath-prefixed ASSETS paths."""
    parts = _relative_path(value).split("/")
    if not parts or parts[0] != "assets":
        return None

    # Source WAD paths use ASSETS/Characters/...; repathed exports insert
    # their prefix after ASSETS, e.g. ASSETS/bum/Characters/....
    if len(parts) > 1 and parts[1] == "characters":
        characters_index = 1
    elif len(parts) > 2 and parts[2] == "characters":
        characters_index = 2
    else:
        return None

    champion_index = characters_index + 1
    skins_index = characters_index + 2
    skin_index = characters_index + 3
    if len(parts) <= skin_index + 1 or parts[skins_index] != "skins":
        return None

    skin_stem = os.path.splitext(parts[skin_index])[0]
    match = re.fullmatch(r"skin(\d+)", skin_stem)
    if not match:
        return None
    return parts[champion_index], int(match.group(1))


def _is_hashed_non_bin_path(value):
    """Recognize root-level WAD-hash filenames such as 0x<hash>.anm."""
    normalized = _relative_path(value)
    if "/" in normalized:
        return False
    stem, extension = os.path.splitext(normalized)
    if not extension or extension.lower() == ".bin":
        return False
    if stem.startswith("0x"):
        stem = stem[2:]
    return WADHasher.is_hash(stem)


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
    return (
        isinstance(value, str)
        and len(value) in (8, 16)
        and _HEX_DIGITS.issuperset(value)
    )


def _resolve_hashed_path(
    value, value_type, hashtables, custom_file_paths=None, resolved_cache=None
):
    """Resolve a typed BIN path hash to its original path when known."""
    if not _hash_text(value):
        return None
    key = value.lower()
    cache_key = (value_type, key)
    if resolved_cache is not None and cache_key in resolved_cache:
        return resolved_cache[cache_key]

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


def _collect_candidates(value, value_type, output, depth=0):
    """Append (type, raw value) for every possible path in a typed BIN value.

    Nothing is resolved here, so the hash tables only have to be searched once,
    for exactly the hashes that the BINs use.
    """
    if depth >= MAX_VALUE_DEPTH:
        return

    # Scalar fields arrive wrapped as BINField at the entry/patch boundary,
    # but list/map scalar members are already raw Python values.
    if value_type in _PATH_SCALARS:
        raw = value.data if _value_field(value) else value
        if value_type == BINType.STRING:
            if _is_asset_string(raw):
                output.append((value_type, raw))
        elif _hash_text(raw):
            output.append((value_type, raw))
        return

    if not _value_field(value):
        return
    next_depth = depth + 1
    if value_type in (BINType.POINTER, BINType.EMBED):
        for nested_field in value.data or ():
            nested_type = nested_field.type
            if nested_type in _PATH_TYPES:
                _collect_candidates(
                    nested_field, nested_type, output, next_depth
                )
    elif value_type in (BINType.LIST, BINType.LIST2):
        item_type = value.value_type
        if item_type in _PATH_TYPES:
            for item in value.data or ():
                _collect_candidates(item, item_type, output, next_depth)
    elif value_type == BINType.MAP:
        key_type = value.key_type
        item_type = value.value_type
        if key_type in _PATH_TYPES or item_type in _PATH_TYPES:
            for key, item in (value.data or {}).items():
                _collect_candidates(key, key_type, output, next_depth)
                _collect_candidates(item, item_type, output, next_depth)
    elif value_type == BINType.OPTION and value.data is not None:
        _collect_candidates(value.data, value.value_type, output, next_depth)


def _entry_candidates(entry):
    output = []
    for field in entry.data or ():
        field_type = field.type
        if field_type in _PATH_TYPES:
            _collect_candidates(field, field_type, output)
    return output


def _patch_candidates(bin_file):
    output = []
    for patch in bin_file.patches or ():
        _collect_candidates(patch.data, patch.type, output)
    return output


def _wanted_hashes(candidates, custom_file_paths, hashes32, hashes64):
    """Add the hashes that resolving these candidates would look up."""
    for value_type, raw in candidates:
        if value_type == BINType.STRING:
            continue
        key = raw.lower()
        if value_type == BINType.FILE:
            if len(key) == 16 and key not in custom_file_paths:
                hashes64.add(key)
        elif len(key) == 8:
            hashes32.add(key)


def _resolve_candidates(candidates, hashtables, custom_file_paths,
                        resolved_cache):
    """Yield (path, kind) for the candidates that are asset paths."""
    for value_type, raw in candidates:
        if value_type == BINType.STRING:
            yield raw, "string"
            continue
        path = _resolve_hashed_path(
            raw, value_type, hashtables, custom_file_paths, resolved_cache
        )
        if path and (_is_asset_string(path) or _is_hashed_non_bin_path(path)):
            yield path, "file" if value_type == BINType.FILE else "hash"


def _clone_value(value):
    """Copy the parts of a parsed BIN value that repathing may change."""
    kind = type(value)
    if kind is list:
        return [_clone_value(item) for item in value]
    if kind is dict:
        return {
            _clone_value(key): _clone_value(item)
            for key, item in value.items()
        }
    if kind is pyRitoFile.bin.BINField:
        return kind(
            value.hash, value.type, value.hash_type, value.key_type,
            value.value_type, _clone_value(value.data)
        )
    # Numbers, strings, tuples, vectors and matrices are never changed.
    return value


def _clone_bin(bin_file):
    """An independent copy of a parsed BIN, much faster than deepcopy."""
    module = pyRitoFile.bin
    patches = bin_file.patches
    return module.BIN(
        signature=bin_file.signature,
        version=bin_file.version,
        is_patch=bin_file.is_patch,
        links=_clone_value(bin_file.links),
        entries=[
            module.BINEntry(entry.hash, entry.type, _clone_value(entry.data))
            for entry in bin_file.entries or ()
        ],
        patches=None if patches is None else [
            module.BINPatch(
                patch.hash, patch.path, patch.type, _clone_value(patch.data)
            )
            for patch in patches
        ],
    )


def _collect_link_targets(value, value_type, output, depth=0):
    """Collect entry hashes referenced by typed LINK values."""
    if depth >= MAX_VALUE_DEPTH:
        return
    if value_type == BINType.LINK:
        raw = value.data if _value_field(value) else value
        if isinstance(raw, str):
            raw = raw.strip().lower()
            if raw:
                output.add(raw)
        elif isinstance(raw, int) and not isinstance(raw, bool):
            output.add(format(raw, "x"))
        return

    if not _value_field(value):
        return
    next_depth = depth + 1
    if value_type in (BINType.LIST, BINType.LIST2):
        for item in value.data or ():
            _collect_link_targets(item, value.value_type, output, next_depth)
    elif value_type in (BINType.POINTER, BINType.EMBED):
        for nested_field in value.data or ():
            _collect_link_targets(
                nested_field, nested_field.type, output, next_depth
            )
    elif value_type == BINType.MAP:
        for key, item in (value.data or {}).items():
            _collect_link_targets(key, value.key_type, output, next_depth)
            _collect_link_targets(item, value.value_type, output, next_depth)
    elif value_type == BINType.OPTION and value.data is not None:
        _collect_link_targets(
            value.data, value.value_type, output, next_depth
        )


def _collect_linked_entry_hashes(bin_file):
    """Collect link targets declared by BIN entries and patches."""
    output = set()
    for entry in bin_file.entries or ():
        for field in getattr(entry, "data", ()) or ():
            _collect_link_targets(field, field.type, output)
    for patch in getattr(bin_file, "patches", ()) or ():
        _collect_link_targets(patch.data, patch.type, output)
    return output


def _collect_entry_linked_hashes(entry):
    """Collect link targets declared by one entry."""
    output = set()
    for field in getattr(entry, "data", ()) or ():
        _collect_link_targets(field, field.type, output)
    return output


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


def visible_tree_entry_hashes(scanned_tree, missing_only=False):
    """Return scanned BIN-object rows that should be visible in the tree."""
    visible = []
    for entry_hash, references in (scanned_tree or {}).items():
        if not references:
            continue
        if missing_only:
            reference_values = (
                references.values()
                if isinstance(references, dict)
                else references
            )
            if not any(not existed for existed, _path in reference_values):
                continue
        visible.append(entry_hash)
    return visible


def _read_bin(path):
    return bin_fast.read(_long_path(path))


def _write_bin(bin_file, path):
    parent = os.path.dirname(os.fspath(path))
    if parent:
        os.makedirs(_long_path(parent), exist_ok=True)
    bin_fast.write(bin_file, _long_path(path))


def _copy_files(jobs):
    """Copy a {destination: source} mapping, a few files at a time."""
    created = set()
    for destination in jobs:
        parent = os.path.dirname(destination)
        if parent not in created:
            os.makedirs(_long_path(parent), exist_ok=True)
            created.add(parent)

    def copy(job):
        destination, source = job
        if os.path.exists(_long_path(destination)) and os.path.samefile(
            _long_path(source), _long_path(destination)
        ):
            return
        shutil.copy2(_long_path(source), _long_path(destination))

    # Copying mostly waits on the disk, not on the CPU, so a few threads help
    # on any processor.
    if len(jobs) < 16 or COPY_THREADS < 2:
        for job in jobs.items():
            copy(job)
        return
    with ThreadPoolExecutor(max_workers=COPY_THREADS) as pool:
        for _ in pool.map(copy, jobs.items()):
            pass


def _same_file_key(path):
    """Compare file paths the way the filesystem does."""
    return os.path.normcase(os.path.abspath(path))


def _relative_to(root, base, filename):
    """os.path.relpath for a file that os.walk(base) found, without the cost."""
    folder = root[len(base):].lstrip("\\/")
    return os.path.join(folder, filename)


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
        self._hashed_asset_paths = {}
        self._resolved_path_cache = None
        self._export_written = set()
        self._export_used = set()
        self._repathed_source_files = set()
        self._required_data_audio_files = set()
        self._consumed_merged_bin_sources = set()
        self._selected_asset_skins = {}

        self._relative_files = {}
        self._custom_file_paths = {}
        self._scan_cache = {}
        self._scan_lock = threading.RLock()
        self._forget_names()

    def _forget_names(self):
        # Only the names that the loaded BINs actually use.
        self._names = {name: {} for name in hash_helper.ALL_HASHES}
        self._names_searched = (set(), set())
        self._names_signature = None

    def _load_names(self, hashes32, hashes64):
        """Search the hash tables for the hashes not already searched for."""
        directories = (
            hash_helper.CDTBHashes.local_dir,
            hash_helper.ExtractedHashes.local_dir,
            hash_helper.CustomHashes.local_dir,
        )
        signature = tuple(
            hash_helper.CustomHashes._file_signature([
                os.path.join(directory, filename)
                for directory in directories
            ])
            for filename in hash_helper.ALL_HASHES
        )
        if signature != self._names_signature:
            self._forget_names()
            self._names_signature = signature
        searched32, searched64 = self._names_searched
        new32 = hashes32 - searched32
        new64 = hashes64 - searched64
        if new32 or new64:
            found = hash_helper.CustomHashes.read_matching_bin_hashes(
                new32, new64
            )
            for filename, table in found.items():
                self._names[filename].update(table)
            searched32.update(new32)
            searched64.update(new64)
        return self._names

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
            self._hashed_asset_paths = {}
            self._resolved_path_cache = None
            self._relative_files = {}
            self._custom_file_paths = {}
            self._scan_cache = {}
            self._repathed_source_files = set()
            self._required_data_audio_files = set()
            self._consumed_merged_bin_sources = set()
            self._selected_asset_skins = {}
            self._export_written = set()
            self._export_used = set()
            self._forget_names()

    def _index_source_file(self, full_path, relative_path):
        relative_path = _relative_path(relative_path)
        key = unify_path(relative_path)
        if key not in self.source_files:
            self.source_files[key] = (full_path, relative_path)
        self._relative_files.setdefault(relative_path, key)
        # A WAD-dumped payload is commonly named 0x<16-digit-hash>.<ext>.
        # BIN FILE stores that bare 16-digit hash. Hashing the literal filename
        # produces an unrelated key, so index the embedded hash directly.
        basename = relative_path.rsplit("/", 1)[-1].split(".", 1)[0]
        if basename.startswith("0x"):
            basename = basename[2:]
        local_file_hash = (
            basename if WADHasher.is_hash(basename) else key
        )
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
                        short_file = _relative_to(
                            root, source_dir, filename
                        ).replace("\\", "/")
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

    def _copy_unchanged_audio_files(self, output_dir):
        """Copy selected audio files byte-for-byte to their original paths."""
        copied = set()
        jobs = {}
        for source_file, relative_path in self.source_files.values():
            if not _is_audio_file(relative_path):
                continue
            output_rel = _relative_path(relative_path)
            if (
                _is_root_data_path(output_rel)
                and output_rel not in self._required_data_audio_files
            ):
                continue
            if output_rel in copied:
                continue
            copied.add(output_rel)
            jobs[_safe_join(output_dir, output_rel)] = source_file
        self._copy_tracked(jobs)
        return len(copied)

    def _copy_tracked(self, jobs):
        _copy_files(jobs)
        self._export_written.update(jobs)
        self._export_used.update(map(_same_file_key, jobs.values()))

    def _clean_output_merged_bins(self, output_dir, merged_bin_keys,
                                  selected_bin_keys):
        """Remove original output copies of BINs whose contents were merged."""
        output_key = _same_file_key(output_dir)
        if any(_same_file_key(path) == output_key for path in self.source_dirs):
            return 0

        selected_paths = {
            _relative_path(self.source_files[key][1])
            for key in selected_bin_keys if key in self.source_files
        }
        removed = 0
        for key in merged_bin_keys:
            source = self.source_files.get(key)
            if source is None:
                continue
            relative = _relative_path(source[1])
            if relative in selected_paths:
                continue
            destination = _safe_join(output_dir, relative)
            try:
                os.remove(_long_path(destination))
                removed += 1
            except FileNotFoundError:
                pass
            except OSError:
                pass
        return removed

    def _is_preserved_hud_icon(self, relative):
        """Keep unreferenced champion HUD Icons2D files for selected skins."""
        parts = _relative_path(relative).split("/")
        if (
            len(parts) >= 6
            and parts[0] == "assets"
            and parts[1] == "characters"
        ):
            champion = parts[2]
            hud_parts = parts[3:5]
        elif (
            len(parts) >= 7
            and parts[0] == "assets"
            and parts[2] == "characters"
        ):
            # Also recognize an already-prefixed ASSETS/<prefix>/ path.
            champion = parts[3]
            hud_parts = parts[4:6]
        else:
            return False
        return (
            hud_parts == ["hud", "icons2d"]
            and champion in self._selected_asset_skins
        )

    def _clean_output_unreferenced_assets(self, output_dir):
        """Keep exported ASSETS plus HUD Icons2D; remove every other stale asset."""
        output_key = _same_file_key(output_dir)
        if any(_same_file_key(path) == output_key for path in self.source_dirs):
            return 0

        assets_dir = None
        try:
            with os.scandir(_long_path(output_dir)) as entries:
                for entry in entries:
                    if (
                        entry.name.casefold() == "assets"
                        and entry.is_dir(follow_symlinks=False)
                    ):
                        assets_dir = entry.path
                        break
        except OSError:
            return 0
        if assets_dir is None:
            return 0

        written = {
            _relative_path(os.path.relpath(path, output_dir))
            for path in self._export_written
        }
        removed = 0
        for root, dirs, files in os.walk(assets_dir, topdown=False):
            for filename in files:
                full_path = os.path.join(root, filename)
                # Derive the relative path from the same extended-length walk.
                relative = _relative_path(
                    os.path.join("assets", os.path.relpath(full_path, assets_dir))
                )
                # Exported dependency assets are protected. The only unreferenced
                # exception is the selected champion's HUD/Icons2D directory.
                if relative in written or self._is_preserved_hud_icon(relative):
                    continue
                try:
                    os.remove(_long_path(full_path))
                    removed += 1
                except OSError:
                    pass
            for dirname in dirs:
                try:
                    os.rmdir(_long_path(os.path.join(root, dirname)))
                except OSError:
                    pass
        return removed

    def _clean_output_root_files(self, output_dir):
        """Remove unexported helper files and root-level hashed payloads."""
        output_key = _same_file_key(output_dir)
        if any(_same_file_key(path) == output_key for path in self.source_dirs):
            return 0

        written = {
            _relative_path(os.path.relpath(path, output_dir))
            for path in self._export_written
        }
        removed = 0
        try:
            with os.scandir(_long_path(output_dir)) as entries:
                for entry in entries:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    relative = _relative_path(entry.name)
                    if (
                        _is_root_cleanup_candidate(relative)
                        and relative not in written
                    ):
                        try:
                            os.remove(_long_path(entry.path))
                            removed += 1
                        except OSError:
                            pass
        except OSError:
            return removed
        return removed

    def _clean_output_data_files(self, output_dir):
        """Remove stale files from only the mod's root DATA directory."""
        output_key = _same_file_key(output_dir)
        # Never prune the source in-place if the user chose a source folder
        # itself as the export destination.
        if any(_same_file_key(path) == output_key for path in self.source_dirs):
            return 0

        data_dir = None
        try:
            with os.scandir(_long_path(output_dir)) as entries:
                for entry in entries:
                    if (
                        entry.name.casefold() == "data"
                        and entry.is_dir(follow_symlinks=False)
                    ):
                        data_dir = entry.path
                        break
        except OSError:
            return 0
        if data_dir is None:
            return 0

        written = {
            _relative_path(os.path.relpath(path, output_dir))
            for path in self._export_written
        }
        removed = 0
        for root, dirs, files in os.walk(data_dir, topdown=False):
            for filename in files:
                full_path = os.path.join(root, filename)
                # Both paths come from the same extended-length DATA walk.
                relative = _relative_path(
                    os.path.join("data", os.path.relpath(full_path, data_dir))
                )
                if _is_root_champion_bin(relative) or relative not in written:
                    try:
                        os.remove(_long_path(full_path))
                        removed += 1
                    except OSError:
                        pass
            for dirname in dirs:
                try:
                    os.rmdir(_long_path(os.path.join(root, dirname)))
                except OSError:
                    pass
        return removed

    def _copy_unused_files(self, output_dir, pruned_keys):
        """Preserve only selected champion HUD icons and ordinary root files.

        ASSETS is rebuilt from the selected BIN dependency graph, with the
        selected champion's HUD/Icons2D folder as the only unreferenced
        exception. Root DATA and unmentioned root helper/hashed files are
        omitted; repathed assets and consumed linked BINs are never copied
        back to their original paths.
        """
        written = {
            _relative_path(os.path.relpath(path, output_dir))
            for path in self._export_written
        }
        output_key = _same_file_key(output_dir)
        seen = set()
        kept = {}       # relative path -> source file, to copy
        used = {}       # relative path -> source file, moved by the export
        for source_dir in self.source_dirs:
            for root, dirs, files in os.walk(source_dir):
                dirs[:] = [
                    name for name in dirs
                    if _same_file_key(os.path.join(root, name)) != output_key
                ]
                for filename in files:
                    relative = _relative_path(
                        _relative_to(root, source_dir, filename)
                    )
                    # The first source folder wins, as it does when indexing.
                    # files.txt is written again for the finished folder.
                    if relative in seen or relative == "files.txt":
                        continue
                    seen.add(relative)
                    if relative in written:
                        continue
                    source = os.path.join(root, filename)
                    # Root DATA is rebuilt from the BINs selected for export.
                    # Do not preserve old paths for repathed assets or orphaned data.
                    if (
                        _is_root_data_path(relative)
                        or _is_root_champion_bin(relative)
                        or _is_root_cleanup_candidate(relative)
                        # Rebuild ASSETS from the selected BIN dependency graph.
                        # Only the selected champion's HUD Icons2D is retained
                        # when those files are not referenced by the selected BINs.
                        or (
                            relative.startswith("assets/")
                            and not self._is_preserved_hud_icon(relative)
                        )
                        or _same_file_key(source) in self._repathed_source_files
                        or _same_file_key(source) in self._consumed_merged_bin_sources
                    ):
                        continue
                    if _same_file_key(source) in self._export_used:
                        used[relative] = source
                    else:
                        kept[relative] = source

        if used:
            needed = self._files_needed_by(kept, pruned_keys)
            for relative, source in used.items():
                if _same_file_key(source) in needed:
                    kept[relative] = source

        _copy_files({
            _safe_join(output_dir, relative): source
            for relative, source in kept.items()
        })
        return len(kept)

    def _files_needed_by(self, kept, pruned_keys):
        """Source files referenced by the BINs that are kept unchanged."""
        bins = {
            _same_file_key(source): source
            for relative, source in kept.items()
            if relative.endswith(".bin")
        }
        # A pruned BIN only matters if some other kept BIN still links to it.
        pruned = {
            _same_file_key(self.source_files[key][0]) for key in pruned_keys
        }
        queue = deque(key for key in bins if key not in pruned)
        visited = set()
        candidates = []
        while queue:
            key = queue.popleft()
            if key in visited:
                continue
            visited.add(key)
            try:
                bin_file = _read_bin(bins[key])
            except Exception:
                continue
            for entry in bin_file.entries or ():
                candidates.extend(_entry_candidates(entry))
            candidates.extend(_patch_candidates(bin_file))
            for link in bin_file.links or ():
                linked_key = self._source_key(link)
                if linked_key is not None:
                    linked = _same_file_key(self.source_files[linked_key][0])
                    if linked in bins:
                        queue.append(linked)

        hashes32 = set()
        hashes64 = set()
        _wanted_hashes(
            candidates, self._custom_file_paths, hashes32, hashes64
        )
        self._load_names(hashes32, hashes64)

        needed = set()
        for path, _kind in _resolve_candidates(
            candidates, self._names, self._custom_file_paths,
            self._resolved_path_cache
        ):
            source_key = self._source_key(path)
            if source_key is not None:
                needed.add(_same_file_key(self.source_files[source_key][0]))
        return needed

    def _write_files_manifest(self, output_dir):
        """Write every relative file path present in the completed mod folder."""
        paths = set()
        output_root = _long_path(output_dir)
        for root, dirs, files in os.walk(output_root):
            dirs.sort()
            files.sort()
            for filename in files:
                relative_path = _relative_path(
                    _relative_to(root, output_root, filename)
                )
                if relative_path and relative_path != "files.txt":
                    paths.add(relative_path)

        files_txt = os.path.join(output_dir, "files.txt")
        with open(_long_path(files_txt), "w", encoding="utf-8", newline="\n") as handle:
            if paths:
                handle.write("\n".join(sorted(paths)) + "\n")
        return len(paths)

    def _file_signature(self, full_path):
        try:
            stat = os.stat(_long_path(full_path))
            return stat.st_size, getattr(
                stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000)
            )
        except OSError:
            return None

    def _parse_for_scan(self, unify_file):
        """Return cached metadata, or a freshly parsed BIN still to be named."""
        full_path, relative_path = self.source_files[unify_file]
        signature = self._file_signature(full_path)
        cached = self._scan_cache.get(unify_file)
        if cached and cached[0] == signature:
            return cached[1], None
        if signature is None:
            return None, None

        bin_file = _read_bin(full_path)
        entries = [
            (str(entry.hash), _entry_candidates(entry))
            for entry in bin_file.entries or ()
        ]
        metadata = {
            "relative_path": relative_path,
            "links": list(bin_file.links or ()),
            "entries": [],
        }
        return metadata, (signature, entries, _patch_candidates(bin_file))

    def _name_scan_metadata(self, unify_file, metadata, pending):
        """Resolve a parsed BIN's names and references, then cache them."""
        signature, parsed_entries, patch_candidates = pending
        entries = metadata["entries"]
        for entry_hash, candidates in parsed_entries:
            refs = []
            seen_refs = set()
            for path, _kind in _resolve_candidates(
                candidates, self._names, self._custom_file_paths,
                self._resolved_path_cache
            ):
                if not self._is_copyable_reference(path):
                    continue
                ref_key = _relative_path(path)
                if ref_key not in seen_refs:
                    seen_refs.add(ref_key)
                    refs.append(path)
            entries.append({
                "hash": entry_hash,
                "name": str(BINHasher.hex_to_raw(self._names, entry_hash)),
                "references": refs,
            })

        # PTCH records belong to the BIN, not to each object entry.
        patch_refs = {}
        for path, _kind in _resolve_candidates(
            patch_candidates, self._names, self._custom_file_paths,
            self._resolved_path_cache
        ):
            if self._is_copyable_reference(path):
                patch_refs.setdefault(_relative_path(path), path)
        if patch_refs:
            entries.append({
                "hash": "__patches__",
                "name": "BIN patch references",
                "references": list(patch_refs.values()),
            })

        self._scan_cache[unify_file] = (signature, metadata)

    def _scan_graph(self, selected):
        """Walk the linked BINs in load order and attach their metadata."""
        def failed(unify_file, error):
            full_path, relative_path = self.source_files[unify_file]
            print(f"bumpath: Warning: Could not scan {relative_path}: {error}")
            self._scan_cache[unify_file] = (
                self._file_signature(full_path),
                {"relative_path": relative_path, "links": [], "entries": []},
            )

        queue = deque(selected)
        visited = set()
        graph = []
        while queue:
            unify_file = queue.popleft()
            if unify_file in visited:
                continue
            visited.add(unify_file)
            if unify_file not in self.source_files:
                continue
            try:
                metadata, pending = self._parse_for_scan(unify_file)
            except Exception as error:
                failed(unify_file, error)
                metadata, pending = None, None
            graph.append((unify_file, metadata, pending))
            if metadata is None:
                continue
            for link in metadata["links"]:
                if is_character_bin(link):
                    continue
                linked_key = self._source_key(link)
                if linked_key is not None and linked_key not in visited:
                    queue.append(linked_key)

        hashes32 = set()
        hashes64 = set()
        for _unify_file, _metadata, pending in graph:
            if pending is None:
                continue
            for entry_hash, candidates in pending[1]:
                if len(entry_hash) == 8:
                    hashes32.add(entry_hash)
                _wanted_hashes(
                    candidates, self._custom_file_paths, hashes32, hashes64
                )
            _wanted_hashes(
                pending[2], self._custom_file_paths, hashes32, hashes64
            )
        if hashes32 or hashes64:
            self._load_names(hashes32, hashes64)

        for index, (unify_file, metadata, pending) in enumerate(graph):
            if pending is None:
                continue
            try:
                self._name_scan_metadata(unify_file, metadata, pending)
            except Exception as error:
                failed(unify_file, error)
                graph[index] = (unify_file, None, None)
        return graph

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
            try:
                all_bins = self.scanned_tree["All_BINs"]

                for unify_file, metadata, _pending in self._scan_graph(selected):
                    relative_path = self.source_files[unify_file][1]
                    all_bins[unify_file] = (True, relative_path)
                    self.linked_bins.setdefault(unify_file, [])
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

                    for item in metadata["entries"]:
                        entry_hash = item["hash"]
                        self.entry_name.setdefault(entry_hash, item["name"])
                        self.entry_prefix.setdefault(
                            entry_hash,
                            self.default_prefix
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
                self._resolved_path_cache = None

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

    def _is_copyable_reference(self, path):
        """Return whether a resolved BIN reference has a local copyable payload."""
        if _is_copyable_asset(path):
            return True
        return (
            _is_hashed_non_bin_path(path)
            and self._source_key(path) is not None
        )

    def _build_hashed_asset_paths(self, references):
        """Assign stable output paths to referenced root-level hashed payloads."""
        paths = sorted(
            {
                _relative_path(path)
                for path, _prefix in references
                if (
                    _is_hashed_non_bin_path(path)
                    and self._source_key(path) is not None
                )
            },
            key=lambda path: (path.casefold(), path),
        )
        return {
            path: (
                f"assets/bum/hashed/hashed_{index:02d}"
                f"{os.path.splitext(path)[1].lower()}"
            )
            for index, path in enumerate(paths, 1)
        }

    def _copy_referenced_assets(self, output_dir, references):
        """Copy ordinary and hash-named payloads to their repathed destinations."""
        copied = set()
        jobs = {}
        for asset, asset_prefix in sorted(
            references, key=lambda item: (item[0].lower(), item[1])
        ):
            source_key = self._source_key(asset)
            if source_key is None:
                continue
            source_file = self.source_files[source_key][0]
            hashed_destination = self._hashed_asset_paths.get(
                _relative_path(asset)
            )
            output_rel = (
                hashed_destination
                if hashed_destination is not None
                else _relative_path(bum_path(asset, asset_prefix))
            )
            if output_rel in copied:
                continue
            copied.add(output_rel)
            jobs[_safe_join(output_dir, output_rel)] = source_file
        self._copy_tracked(jobs)
        return len(copied)

    def _collect_references(self, bin_files, skip_audio_files=False):
        """Return (path, prefix) for every asset these BINs reference.

        Also loads the names that repathing the same BINs is going to need.
        """
        pending = []
        for bin_file in bin_files:
            for entry in bin_file.entries or ():
                candidates = _entry_candidates(entry)
                if candidates:
                    pending.append(
                        (self._prefix_for_entry(entry.hash), candidates)
                    )
            candidates = _patch_candidates(bin_file)
            if candidates:
                pending.append(
                    (self._prefix_for_entry("__patches__"), candidates)
                )

        hashes32 = set()
        hashes64 = set()
        for _prefix, candidates in pending:
            _wanted_hashes(
                candidates, self._custom_file_paths, hashes32, hashes64
            )
        self._load_names(hashes32, hashes64)

        references = set()
        for prefix, candidates in pending:
            for path, _kind in _resolve_candidates(
                candidates, self._names, self._custom_file_paths,
                self._resolved_path_cache
            ):
                if self._skip_audio_reference(path, skip_audio_files):
                    continue
                if self._is_copyable_reference(path):
                    references.add((path, prefix))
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
                    and not self._skip_audio_reference(path, skip_audio_files)
                ):
                    hashed_destination = self._hashed_asset_paths.get(
                        _relative_path(path)
                    )
                    if hashed_destination is not None:
                        # FILE/HASH stores the WAD path hash, not the filename.
                        # Rewrite that hash to the stable relocated payload path.
                        updated = WADHasher.raw_to_hex(hashed_destination)
                        file_hash_paths[updated] = hashed_destination
                    elif _is_repathable_path(path):
                        path_prefix = self._asset_prefixes.get(
                            _relative_path(path), prefix
                        )
                        bumped = bum_path(path, path_prefix)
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
            if value.value_type not in _PATH_TYPES:
                return value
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
                if nested_field.type in _PATH_TYPES:
                    self._repath_field(
                        nested_field, prefix, hashtables, file_hash_paths,
                        next_depth, skip_audio_files=skip_audio_files
                    )
        elif value_type == BINType.MAP:
            if (
                value.key_type not in _PATH_TYPES
                and value.value_type not in _PATH_TYPES
            ):
                return value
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
                for key, item in (value.data or {}).items()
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
                        protected_bins=None, delete_linked_files=True,
                        merged_bin_keys=None):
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
        merged_linked_keys = set()
        if merged_bin_keys is None:
            merged_bin_keys = set()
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
            # Track the resolved BIN identity rather than comparing the
            # physical hashed filename with the logical path in BIN.links.
            merged_linked_keys.add(linked_key)
            merged_bin_keys.add(linked_key)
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
                self._relative_files.get(_relative_path(link))
                not in merged_linked_keys
                and self._relative_files.get(_strip_prefix_segment(link))
                not in merged_linked_keys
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
                       protected_linked_bin_keys=None,
                       consumed_linked_bin_keys=None):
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

        vfx_class = BINHasher.raw_to_hex("vfxsystemdefinitiondata").lower()
        texture_resource_class = BINHasher.raw_to_hex("textureresource").lower()
        vfx_entries = []
        remaining = []
        for entry in bin_file.entries or ():
            entry_type = str(entry.type).lower()
            # TextureResource entries belong with the skin's separated VFX
            # data, not in the regular skin BIN. Their FILE references are
            # collected later from the generated VFX BIN like other entries.
            if entry_type in (vfx_class, texture_resource_class):
                vfx_entries.append(entry)
            else:
                remaining.append(entry)

        normalized = _normalize(bin_path)
        champion = None
        if "characters/" in normalized:
            parts = normalized.split("characters/", 1)[1].split("/")
            if parts and parts[0]:
                champion = parts[0]
        stem = os.path.splitext(os.path.basename(bin_path))[0].lower()
        if not self._is_skin_bin(stem + ".bin"):
            return None

        if champion:
            champion_name = champion[:1].upper() + champion[1:]
            file_name = f"{champion}_vfx_{stem}.bin"
            link_name = f"{champion_name}_vfx_{stem}.bin"
            # SkinN BINs live in data/characters/<champion>/skins/.
            # Keep the generated VFX BIN beside the champion's other BINs.
            champion_dir = os.path.dirname(
                os.path.dirname(os.path.abspath(bin_path))
            )
            new_bin_path = os.path.join(champion_dir, file_name)
            link_string = f"DATA/Characters/{champion_name}/{link_name}"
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
            new_bin_path = os.path.join(data_root, "data", file_name)
            link_string = "DATA/" + link_name

        linked_bin_files = linked_bin_files or {}
        protected_linked_bin_keys = set(protected_linked_bin_keys or ())
        consumed_linked_bin_keys = (
            consumed_linked_bin_keys
            if consumed_linked_bin_keys is not None else set()
        )

        # Follow the selected skin's linked-BIN graph in load order. Keep the
        # logical link names as well as source-index paths so hashed WAD names
        # still retain their real directory semantics.
        linked_order = []
        linked_paths = {}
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
            linked_paths.setdefault(linked_key, []).append(link)
            visited_linked.add(linked_key)
            linked_bin = linked_bin_files[linked_key]
            if linked_bin is bin_file:
                continue
            linked_order.append(linked_key)
            pending_links.extend(reversed(linked_bin.links or ()))

        def is_animation_bin(linked_key):
            paths = list(linked_paths.get(linked_key, ()))
            source = self.source_files.get(linked_key)
            if source is not None:
                paths.append(source[1])
            return any(
                "animations" in _relative_path(path).split("/")
                for path in paths
            )

        linked_vfx_keys = set()
        linked_texture_resource_keys = set()
        for linked_key in linked_order:
            if linked_key in protected_linked_bin_keys:
                continue
            linked_bin = linked_bin_files[linked_key]
            entry_types = {
                str(entry.type).lower()
                for entry in (linked_bin.entries or ())
            }
            if vfx_class in entry_types:
                linked_vfx_keys.add(linked_key)
            if texture_resource_class in entry_types:
                linked_texture_resource_keys.add(linked_key)

        if (
            not vfx_entries
            and not linked_vfx_keys
            and not linked_texture_resource_keys
        ):
            return None

        # A linked VFX BIN owns all of its entries. Include its linked companion
        # BINs too, then follow any arbitrary entry LINKs into other BINs. When
        # one entry in a linked BIN is required by the VFX graph, that complete
        # BIN follows it; no entry-class allow-list is needed.
        vfx_related_keys = set(linked_vfx_keys)
        vfx_dependencies = set()
        for entry in vfx_entries:
            vfx_dependencies.update(_collect_entry_linked_hashes(entry))
        changed = True
        while changed:
            changed = False

            for linked_key in tuple(vfx_related_keys):
                linked_bin = linked_bin_files[linked_key]
                previous_count = len(vfx_dependencies)
                vfx_dependencies.update(
                    _collect_linked_entry_hashes(linked_bin)
                )
                if len(vfx_dependencies) != previous_count:
                    changed = True

                for link in linked_bin.links or ():
                    if is_character_bin(link):
                        continue
                    child_key = self._source_key(link)
                    if child_key is None or child_key not in linked_bin_files:
                        continue
                    linked_paths.setdefault(child_key, []).append(link)
                    if (
                        child_key in protected_linked_bin_keys
                        or child_key in vfx_related_keys
                        or (
                            is_animation_bin(child_key)
                            and child_key not in linked_vfx_keys
                        )
                    ):
                        continue
                    vfx_related_keys.add(child_key)
                    changed = True

            for linked_key in linked_order:
                if (
                    linked_key in protected_linked_bin_keys
                    or linked_key in vfx_related_keys
                    or is_animation_bin(linked_key)
                ):
                    continue
                linked_bin = linked_bin_files[linked_key]
                if any(
                    str(getattr(entry, "hash", "")).lower() in vfx_dependencies
                    for entry in (linked_bin.entries or ())
                ):
                    vfx_related_keys.add(linked_key)
                    changed = True

        main_hashes = {
            str(getattr(entry, "hash", "")).lower()
            for entry in remaining
            if getattr(entry, "hash", None) is not None
        }
        vfx_hashes = {
            str(getattr(entry, "hash", "")).lower()
            for entry in vfx_entries
            if getattr(entry, "hash", None) is not None
        }

        original_link_lists = {
            key: list(linked_bin_files[key].links or ())
            for key in linked_order
        }
        processed_linked_keys = set()
        texture_resource_consumed_keys = set()

        # Every non-animation companion is consumed. VFX-related companions
        # go into the VFX BIN; other linked companions go into the skin BIN.
        # TextureResource entries are the exception: route those entries into
        # the generated VFX BIN even when their companion BIN also has
        # non-VFX entries.
        for linked_key in linked_order:
            if linked_key in protected_linked_bin_keys:
                continue
            if (
                is_animation_bin(linked_key)
                and linked_key not in vfx_related_keys
            ):
                continue

            linked_bin = linked_bin_files[linked_key]
            move_to_vfx = linked_key in vfx_related_keys
            for entry in linked_bin.entries or ():
                entry_hash = str(getattr(entry, "hash", "")).lower()
                is_texture_resource = (
                    str(getattr(entry, "type", "")).lower()
                    == texture_resource_class
                )
                if is_texture_resource:
                    texture_resource_consumed_keys.add(linked_key)

                if move_to_vfx or is_texture_resource:
                    if (
                        not entry_hash
                        or (
                            entry_hash not in main_hashes
                            and entry_hash not in vfx_hashes
                        )
                    ):
                        vfx_entries.append(entry)
                        if entry_hash:
                            vfx_hashes.add(entry_hash)
                else:
                    if (
                        not entry_hash
                        or (
                            entry_hash not in main_hashes
                            and entry_hash not in vfx_hashes
                        )
                    ):
                        remaining.append(entry)
                        if entry_hash:
                            main_hashes.add(entry_hash)

            linked_bin.entries = []
            processed_linked_keys.add(linked_key)

        # Removing emptied companion BINs must not lose dependencies they
        # declared themselves. Expand those links into each surviving parent
        # in their original order.
        removable_linked_keys = {
            key for key in processed_linked_keys
            if not (linked_bin_files[key].entries or ())
            and not (getattr(linked_bin_files[key], "patches", ()) or ())
        }
        # These files' VFX-related contents are now represented by the source
        # skin BIN or its generated champion_vfx_skinN BIN.
        consumed_linked_bin_keys.update(
            removable_linked_keys
            & (vfx_related_keys | texture_resource_consumed_keys)
        )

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
                normalized_link = _relative_path(link)
                if normalized_link not in seen_paths:
                    seen_paths.add(normalized_link)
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
        if not any(link.lower() == link_string.lower() for link in bin_file.links):
            bin_file.links.append(link_string)

        if output_bin_objects is not None:
            output_bin_objects[new_bin_path] = new_bin
        if write:
            _write_bin(new_bin, new_bin_path)
            _write_bin(bin_file, bin_path)
            print(
                f"bumpath: Finish: Split {len(vfx_entries)} entries "
                f"to {new_bin_path}."
            )
        return new_bin_path

    def bum(self, output_dir, ignore_missing=False, combine_linked=False,
            split_vfx=None, consolidate_assets=True, skip_audio_files=False,
            keep_hash_cache=False):
        """Write repathed BINs/assets while preserving each asset's relative hierarchy.

        consolidate_assets is retained as an ignored compatibility argument;
        assets are no longer moved into skin-specific folders.
        """
        with self._scan_lock:
            # Keep the old keyword for compatibility, but VFX splitting is
            # now automatic: only Combine Linked BINs disables it.
            split_vfx = not bool(combine_linked)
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
            self._selected_asset_skins = {}
            for key in selected:
                source = self.source_files.get(key)
                if source is None:
                    continue
                skin_index = root_skin_index(source[1])
                parts = _relative_path(source[1]).split("/")
                if skin_index is not None and len(parts) == 5:
                    champion = parts[2]
                    self._selected_asset_skins.setdefault(
                        champion, set()
                    ).add(skin_index)
            self._resolved_path_cache = {}
            self._export_written = set()
            self._export_used = set()
            self._repathed_source_files = set()
            self._required_data_audio_files = set()
            self._consumed_merged_bin_sources = set()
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
                pruned_keys = set()
                consumed_linked_bin_keys = set()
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
                                seed_linked_files[linked_key] = _clone_bin(
                                    linked_bin
                                )

                        main_path = _safe_join(
                            output_dir, _relative_path(source[1])
                        )
                        seed_consumed_linked_keys = set()
                        split_path = self._split_vfx_bin(
                            main_path,
                            output_dir,
                            bin_file=bins.get(seed),
                            linked_bin_files=seed_linked_files,
                            write=False,
                            output_bin_objects=split_bin_objects,
                            protected_linked_bin_keys=protected_root_keys,
                            consumed_linked_bin_keys=seed_consumed_linked_keys,
                        )
                        if not split_path:
                            continue

                        split_bins_by_seed[seed] = split_bin_objects[split_path]
                        consumed_linked_bin_keys.update(
                            key for key in seed_consumed_linked_keys
                            if key not in seed_shared_keys
                        )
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
                                "vfx_consumed": (
                                    linked_key in seed_consumed_linked_keys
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
                            if all(state["vfx_consumed"] for state in states):
                                consumed_linked_bin_keys.add(linked_key)

                    if split_bins_by_seed:
                        original_bin_keys = set(bins)
                        reachable = self._reachable_bin_keys(
                            selected, bins, split_bins_by_seed
                        )
                        # BINs that are no longer linked are not rewritten;
                        # the originals are kept with the other unused files.
                        pruned_keys = original_bin_keys - reachable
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

                # Record the source files that have been absorbed into either
                # a split VFX BIN or a combined source BIN. Do not copy them back.
                self._consumed_merged_bin_sources = {
                    _same_file_key(self.source_files[key][0])
                    for key in consumed_linked_bin_keys
                    if key in self.source_files
                }

                # Collect every referenced payload before writing. This lets
                # missing-file validation stop the operation before partial output.
                reference_bins = [*bins.values(), *split_bin_objects.values()]
                references = self._collect_references(
                    reference_bins, skip_audio_files=skip_audio_files
                )
                self._repathed_source_files = {
                    _same_file_key(self.source_files[source_key][0])
                    for path, _prefix in references
                    for source_key in (self._source_key(path),)
                    if source_key is not None
                }
                self._required_data_audio_files = set()
                if skip_audio_files:
                    audio_references = self._collect_references(
                        reference_bins, skip_audio_files=False
                    )
                    self._required_data_audio_files = {
                        _relative_path(path)
                        for path, _prefix in audio_references
                        if _is_audio_file(path) and _is_root_data_path(path)
                    }

                self._hashed_asset_paths = self._build_hashed_asset_paths(
                    references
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
                        bin_file, self._names,
                        file_hash_paths, skip_audio_files=skip_audio_files
                    )

                    output_path = _safe_join(output_dir, _relative_path(relative_path))
                    _write_bin(bin_file, output_path)
                    self._export_written.add(output_path)
                    self._export_used.add(_same_file_key(source[0]))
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
                        split_bin, self._names,
                        file_hash_paths, skip_audio_files=skip_audio_files
                    )
                    _write_bin(split_bin, split_path)
                    self._export_written.add(split_path)
                    print(f"bumpath: Finish: Write VFX BIN {split_path}")

                # Copy every referenced file. Hashed non-BIN payloads use
                # assets/bum/hashed/hashed_NN.<ext>; ordinary assets retain
                # their selected prefix and original relative hierarchy.
                result["assets_copied"] += self._copy_referenced_assets(
                    output_dir, references
                )

                if skip_audio_files:
                    preserved_audio = self._copy_unchanged_audio_files(output_dir)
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
                    for seed in selected:
                        result["combined"] += self._combine_linked(
                            seed,
                            links_of,
                            bin_outputs,
                            parsed_bins=bins,
                            protected_bins=selected_roots,
                            delete_linked_files=False,
                            merged_bin_keys=consumed_linked_bin_keys,
                        )
                    self._consumed_merged_bin_sources = {
                        _same_file_key(self.source_files[key][0])
                        for key in consumed_linked_bin_keys
                        if key in self.source_files
                    }

                kept_count = self._copy_unused_files(output_dir, pruned_keys)
                result["files_kept"] = kept_count
                merged_bins_removed = self._clean_output_merged_bins(
                    output_dir, consumed_linked_bin_keys, selected
                )
                result["merged_bins_removed"] = merged_bins_removed
                if merged_bins_removed:
                    print(
                        f"bumpath: Finish: Remove {merged_bins_removed} "
                        "linked BINs already merged into their parent BINs."
                    )
                if kept_count:
                    print(
                        f"bumpath: Finish: Keep {kept_count} other files "
                        "unchanged."
                    )

                removed_unreferenced_assets = (
                    self._clean_output_unreferenced_assets(output_dir)
                )
                result["unreferenced_assets_removed"] = removed_unreferenced_assets
                if removed_unreferenced_assets:
                    print(
                        f"bumpath: Finish: Remove {removed_unreferenced_assets} "
                        "unreferenced ASSETS files (preserving champion HUD Icons2D)."
                    )

                removed_data_files = self._clean_output_data_files(output_dir)
                result["data_files_removed"] = removed_data_files
                if removed_data_files:
                    print(
                        f"bumpath: Finish: Remove {removed_data_files} "
                        "unreferenced root DATA files."
                    )

                removed_root_files = self._clean_output_root_files(output_dir)
                result["root_files_removed"] = removed_root_files
                if removed_root_files:
                    print(
                        f"bumpath: Finish: Remove {removed_root_files} "
                        "unmentioned root-level BIN/PY/JSON and hashed payload files."
                    )

                # binToPY reads files.txt as a plain path list. Include every
                # file now present under assets/ and data/, not only FILE hashes
                # that happened to be rewritten during this Bumpath operation.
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
                self._hashed_asset_paths = {}
                self._resolved_path_cache = None
                self._export_written = set()
                self._export_used = set()
                self._repathed_source_files = set()
                self._required_data_audio_files = set()
                self._consumed_merged_bin_sources = set()
                self._selected_asset_skins = {}
                if not keep_hash_cache:
                    self._forget_names()