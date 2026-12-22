"""Persistent, isolated worker process for the Bumpath engine.

The GUI sends small commands to this process. Source indexes, parsed BIN
metadata, and hash-table caches remain resident between operations.
"""
import os
import sys
import threading
import traceback
from time import monotonic


class _PipeWriter:
    """Forward worker log lines to the parent without writing to a console."""

    def __init__(self, connection):
        self.connection = connection
        self.buffer = ""
        self.pending_lines = []

    def write(self, value):
        if not value:
            return 0
        self.buffer += str(value)
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            self.pending_lines.append(line)
            if len(self.pending_lines) >= 64:
                self.flush()
        return len(value)

    def flush(self):
        if self.buffer:
            self.pending_lines.append(self.buffer)
            self.buffer = ""
        if self.pending_lines:
            batch = "\n".join(self.pending_lines)
            self.pending_lines.clear()
            self._send(batch)

    def _send(self, line):
        try:
            self.connection.send({"kind": "log", "text": line})
        except (BrokenPipeError, EOFError, OSError):
            pass




def _hash_directories(hash_helper):
    """Current configured directories, normalized for stable comparisons."""
    return tuple(
        os.path.normcase(os.path.abspath(directory))
        for directory in (
            hash_helper.CDTBHashes.local_dir,
            hash_helper.ExtractedHashes.local_dir,
            hash_helper.CustomHashes.local_dir,
        )
    )


def _hash_table_file_signature(hash_helper):
    """Cheap stat-only signature for all six hash tables."""
    sources = (
        hash_helper.CDTBHashes.local_dir,
        hash_helper.ExtractedHashes.local_dir,
        hash_helper.CustomHashes.local_dir,
    )
    return tuple(
        (
            filename,
            hash_helper.CustomHashes._file_signature([
                os.path.join(directory, filename)
                for directory in sources
            ]),
        )
        for filename in hash_helper.ALL_HASHES
    )


def _refresh_hash_configuration(engine, setting, hash_helper, state):
    """Refresh settings and invalidate only caches affected by hash changes."""
    setting.init()
    hash_helper.init()

    directories = _hash_directories(hash_helper)
    directories_changed = directories != state.get("directories")
    signature = _hash_table_file_signature(hash_helper)
    tables_changed = signature != state.get("tables")

    if directories_changed or tables_changed:
        # Cached scan metadata contains resolved path strings, so it must be
        # rebuilt when the lookup tables or their locations change.
        engine._scan_cache.clear()
        engine.entry_name.clear()
        engine.scanned_tree = {}
        engine.linked_bins = {}
        engine._resolved_path_cache = None
        hash_helper.Storage.free_all_hashes()

    state["directories"] = directories
    state["tables"] = signature


def _preindex_all_bins(engine, hash_helper):
    """Warm scan metadata and both hash-table groups for every source BIN.

    This runs in the background after source indexing. It deliberately emits no
    progress messages: the GUI remains quiet while the worker builds its cache.
    """
    with engine._scan_lock:
        bin_keys = [
            key
            for key, (_full_path, relative_path) in engine.source_files.items()
            if str(relative_path).lower().endswith(".bin")
        ]
        if not bin_keys:
            return 0

        engine._resolved_path_cache = {}
        indexed = 0
        try:
            hash_helper.Storage.read_bin_hashes()
            for key in bin_keys:
                try:
                    metadata = engine._cached_scan_metadata(
                        key, lazy_wad_hashes=True
                    )
                except Exception:
                    # Keep malformed or unusual BINs for the normal scan/export
                    # fallback path rather than failing source-folder import.
                    continue
                if metadata is not None:
                    indexed += 1

            # A source folder may contain no FILE fields. Load WAD tables
            # anyway so the first export never has to perform this cold load.
            hash_helper.Storage.read_wad_hashes()
            return indexed
        finally:
            engine._resolved_path_cache = None


def _source_snapshot(engine):
    """Return one selector row per skin index.

    A row may contain multiple root BIN keys when a champion has multiple
    character folders. All other indexed BINs remain worker-side dependencies.
    """
    return {
        "source_dirs": list(engine.source_dirs),
        "source_skins": [
            (
                f"Skin{skin_index}",
                tuple(keys),
                any(engine.source_bins.get(key, False) for key in keys),
            )
            for skin_index, keys in sorted(engine.source_skins.items())
        ],
    }


def _worker_main(connection):
    """Process commands until shutdown; unload hash tables after idle time."""
    writer = _PipeWriter(connection)
    sys.stdout = writer
    sys.stderr = writer

    try:
        from . import setting, hash_helper
        from .bumpath import Bum

        setting.init()
        hash_helper.init()
        engine = Bum()
        hash_state = {
            "directories": _hash_directories(hash_helper),
            "tables": _hash_table_file_signature(hash_helper),
        }
        connection.send({"kind": "ready"})
    except Exception:
        try:
            connection.send({
                "kind": "fatal",
                "error": traceback.format_exc(),
            })
        except Exception:
            pass
        return

    idle_timeout = 60
    operation_lock = threading.RLock()
    preindex_state_lock = threading.Lock()
    preindex_state = {"generation": 0, "completed_at": None}

    def invalidate_preindex():
        with preindex_state_lock:
            preindex_state["generation"] += 1
            preindex_state["completed_at"] = None

    def start_background_preindex():
        with preindex_state_lock:
            preindex_state["generation"] += 1
            preindex_state["completed_at"] = None
            generation = preindex_state["generation"]

        def run_preindex():
            try:
                # Serialize hash-table/cache access against scan, export, reset,
                # and idle cleanup. A user action can safely wait for the warm-up.
                with operation_lock:
                    with preindex_state_lock:
                        if generation != preindex_state["generation"]:
                            return
                    try:
                        _preindex_all_bins(engine, hash_helper)
                    finally:
                        # Start the idle-release window after pre-indexing
                        # finishes, not when the source-folder request began.
                        with preindex_state_lock:
                            if generation == preindex_state["generation"]:
                                preindex_state["completed_at"] = monotonic()
            except Exception:
                # Pre-indexing is opportunistic. A later normal scan/export
                # remains responsible for reporting any real input-file errors.
                pass

        threading.Thread(
            target=run_preindex,
            name="LtMAO-Bumpath-Preindex",
            daemon=True,
        ).start()

    while True:
        try:
            if not connection.poll(idle_timeout):
                # Do not unload tables in the middle of a background pre-index,
                # or immediately after it finishes. Leave a full idle window
                # for the user to select skins and start the first export.
                with operation_lock:
                    with preindex_state_lock:
                        warmup_recent = (
                            preindex_state["completed_at"] is not None
                            and monotonic() - preindex_state["completed_at"]
                            < idle_timeout
                        )
                    if not warmup_recent:
                        hash_helper.Storage.free_all_hashes()
                continue

            message = connection.recv()
        except (EOFError, OSError):
            break

        request_id = message.get("id", 0)
        command = message.get("command")
        payload = message.get("payload") or {}

        if command == "shutdown":
            try:
                writer.flush()
                connection.send({"kind": "result", "id": request_id, "result": {"ok": True}})
            except Exception:
                pass
            break

        try:
            if command == "add_sources":
                invalidate_preindex()
                with operation_lock:
                    engine.add_source_dirs(payload.get("paths", ()))
                    result = _source_snapshot(engine)
                start_background_preindex()

            elif command == "reorder_sources":
                invalidate_preindex()
                with operation_lock:
                    default_prefix = engine.default_prefix
                    engine.reset()
                    engine.default_prefix = default_prefix
                    engine.add_source_dirs(payload.get("paths", ()))
                    result = _source_snapshot(engine)
                start_background_preindex()

            elif command == "reset":
                invalidate_preindex()
                with operation_lock:
                    engine.reset()
                    hash_helper.Storage.free_all_hashes()
                    result = _source_snapshot(engine)

            elif command == "scan":
                with operation_lock:
                    _refresh_hash_configuration(
                        engine, setting, hash_helper, hash_state
                    )
                    engine.default_prefix = payload.get(
                        "default_prefix", engine.default_prefix
                    )
                    engine.entry_prefix.update(payload.get("entry_prefix") or {})
                    tree = engine.scan(
                        selected_bins=payload.get("selected_bins", ()),
                        keep_hash_cache=True,
                    )
                    result = {
                        "tree": tree,
                        "entry_name": dict(engine.entry_name),
                        "entry_prefix": dict(engine.entry_prefix),
                    }

            elif command == "export":
                with operation_lock:
                    _refresh_hash_configuration(
                        engine, setting, hash_helper, hash_state
                    )
                    engine.default_prefix = payload.get(
                        "default_prefix", engine.default_prefix
                    )
                    engine.entry_prefix.update(payload.get("entry_prefix") or {})
                    selected = set(payload.get("selected_bins") or ())
                    for key in engine.source_bins:
                        engine.source_bins[key] = key in selected
                    result = engine.bum(
                        payload["output_dir"],
                        ignore_missing=payload.get("ignore_missing", True),
                        combine_linked=payload.get("combine_linked", False),
                        split_vfx=payload.get("split_vfx", True),
                        skip_audio_files=payload.get("skip_audio_files", False),
                        keep_hash_cache=True,
                    )

            else:
                raise ValueError(f"Unknown Bumpath worker command: {command}")

            writer.flush()
            connection.send({
                "kind": "result",
                "id": request_id,
                "result": {"ok": True, "data": result},
            })

        except Exception as error:
            writer.flush()
            try:
                connection.send({
                    "kind": "result",
                    "id": request_id,
                    "result": {
                        "ok": False,
                        "error": str(error),
                        "traceback": traceback.format_exc(),
                    },
                })
            except (BrokenPipeError, EOFError, OSError):
                break

    invalidate_preindex()
    try:
        with operation_lock:
            hash_helper.Storage.free_all_hashes()
        writer.flush()
        connection.close()
    except Exception:
        pass
