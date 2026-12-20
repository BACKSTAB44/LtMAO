# LtMAO — Claude handoff

## Repository state

- Repository: `BACKSTAB44/LtMAO`
- Working branch: `hash-helper-optimization`
- Production/base branch: `ritobin-update`
- Base commit: `17a65ad9d3c4e821cfec4adb7707b70c6f1a6cce`
- Latest implementation commit before the handoff document: `1f3b13d4e4344f722a36ada38c38b6276c7278cc`
- Three documentation commits were added for this handoff and its corrections; the branch is now 23 commits ahead and 0 behind `ritobin-update`.
- Use the live `hash-helper-optimization` branch HEAD for the current commit; the code implementation commit above is separate from the handoff-document commits.
- `ritobin-update` was not modified. Keep further work isolated on `hash-helper-optimization` unless explicitly asked otherwise.

## Goal and user feedback

This branch focused on reducing hash synchronization and WAD hash-extraction overhead, while keeping the GUI responsive. The user has confirmed that hash operations are now faster. They also asked to remove unnecessary elapsed-time tracking, and most recently asked for the local version to appear in the title bar on the very first main-window frame rather than appearing after the asynchronous version check.

No benchmark suite or Windows runtime test has been run by the assistant. Do not describe speedups as measured. The user's report that hashes are faster is qualitative feedback.

## Current changes relative to `ritobin-update`

The optimization changes eight source/test paths (five implementation files and three test files), plus this handoff document:

1. `src/LtMAO/hash_helper.py`
2. `src/LtMAO/pyRitoFile/bin_hash_extract.py`
3. `src/LtMAO/pyRitoFile/wad.py`
4. `src/LtMAO/qtGUI/__init__.py`
5. `src/LtMAO/qtGUI/control.py`
6. `tests/test_hash_extraction_fastpath.py` (new)
7. `tests/test_hash_sync_cache.py` (new)
8. `tests/test_wad_tool.py` (modified)

### 1. BIN hash extraction fast path — `bin_hash_extract.py`

- `_scan_mode()` tries the common 4-byte `Hash` layout first.
- The more expensive recursive `resolve_object_body_hash_widths()` fallback is only used when the narrow scan does not find a valid result.
- Candidate game paths are collected in an entry-local map. Failed narrow scans therefore cannot leak false-positive or misaligned strings into the final result.
- Tests cover the normal narrow path (resolver not called) and a wider-hash case (resolver used as fallback).

### 2. WAD hash extraction and CDTB sync — `hash_helper.py`

WAD extraction:
- Added `_unique_wad_payloads(chunks)` to skip repeated entries that point at the same payload. The identity key is `(offset, compressed_size, decompressed_size, compression_type, extension)`; extension remains part of the key because it affects parsing.
- WAD candidate work is processed in batches, with per-batch/local maps and worker threads.
- The low-allocation BIN hash extraction path is used when parsing BIN payloads.
- Extraction summaries retain useful counts (candidates, duplicate payloads skipped, direct assets, recovery scans, BIN/SKN/SKL/unknown counts, and decompressed MiB), but no elapsed-time measurements.

CDTB synchronization:
- `requests` is imported lazily in the worker rather than during normal module import.
- Downloads use streamed responses and close responses through a context manager.
- Conditional GET uses saved ETags; a valid HTTP 304 leaves the existing local file untouched.
- HTTP 200 downloads go to a temporary `.download.tmp` file and replace the destination only after a successful download, preserving the old table if a transfer fails.
- Request timeout is `(10, 60)`.
- A local `.sync-complete` marker caches a successful full sync for six hours (`CDTB_SYNC_INTERVAL_SECONDS = 6 * 60 * 60`). The cache is used only when all six expected CDTB files exist and the previous full sync succeeded. Missing files, a stale/missing marker, or `force=True` trigger a sync.
- The marker is updated only after all six files succeed. ETag metadata is stored locally in `etag.json`.
- `sync_all(force=False)` is the normal cached path. `sync_all(force=True)` bypasses the six-hour cache.

Important user-log context:
- The supplied first-sync log showed all six tables downloading with HTTP 200. The large `hashes.game.txt` download was about 223 MB and took about 37.5 seconds; all six syncs completed in about 37.7 seconds overall.
- This was a full initial download, not a cost caused by elapsed-time tracking. The six-hour marker is intended to avoid repeating the full download on subsequent launches.
- Progress messages approximately every MiB are still present during a real download. This is logging only; no per-chunk elapsed-time calculation remains.

Timing:
- Removed all `time.perf_counter()` usage and elapsed-time output from `hash_helper.py` after the user said duration tracking was unnecessary.
- `time.time()` remains for the six-hour cache age check; it is part of cache validity, not performance profiling.

### 3. WAD reader and hash lookup — `wad.py`

- WAD chunk TOCs are read as one bulk byte block and decoded with `struct.Struct.iter_unpack()` rather than issuing several small reads for every field of every chunk.
- Added packed layouts:
  - v1: `<QIIIB?H`
  - v2/v3: `<QIIIB?HQ`
- Extension detection has fast set-based handling for common simple extensions and a tuple for compound extensions such as `template.html` and `min.js`. Legacy suffix matching remains as fallback.
- `WAD.un_hash()` now uses direct game/LCU table lookups instead of repeated helper calls and table scans.
- Lookup priority intentionally remains LCU first, then game, matching `WADHasher.hex_to_raw()` which checks the reversed hash-table name order.
- Unknown hashes remain unchanged.

### 4. GUI sync action and initial title version — `qtGUI/control.py`, `qtGUI/__init__.py`

Manual CDTB sync:
- Added a `🔄 Sync CDTB now` button to the hash-helper page.
- It runs `CDTBHashes.sync_all(force=True)` in a `SafeThread`, bypassing the six-hour cache without blocking the UI.

Title bar:
- Added `read_local_version()` to read the local `version` file.
- `build_main_window()` reads and stores the local version before constructing the title bar.
- `build_title_bar()` initializes its label with `LtMAO-ritobin-update V<local-version>` (currently the local file says `20112026.0`), so the first visible main-window frame already has the version.
- The asynchronous `check_version()` still checks GitHub in the background. It only updates the title if a different remote version is found; when the versions match or the network fails, the initial local-version title stays as-is.
- The title update still uses the Qt signal bridge, so the widget is changed on the GUI thread.

## Tests added/modified

- `tests/test_hash_extraction_fastpath.py`:
  - narrow BIN layout should avoid the recursive width resolver;
  - wide layout should invoke the resolver fallback;
  - duplicate payload identities are removed, but entries sharing an offset with different extensions are retained.
- `tests/test_hash_sync_cache.py`:
  - recent successful marker skips network;
  - force refresh bypasses the cache and writes marker/ETag state;
  - a missing table forces refresh even when a marker exists.
- `tests/test_wad_tool.py`:
  - bulk WAD v1/v2/v3 TOC decoding and checksum handling;
  - common/compound/legacy extension cases;
  - LCU-first lookup, game-table fallback, and unknown-hash preservation.

**Validation status:** These tests have been authored but were not executed in the assistant environment or the user's Windows runtime. No relevant GitHub Actions run/status was available. Run the tests on the user's bundled Windows Python before merging.

## Suggested next verification

1. Launch the app with internet disabled: confirm the first main-window frame already shows `LtMAO-ritobin-update V20112026.0`.
2. Launch online when the remote version matches: confirm the title does not visibly change after startup.
3. Simulate/check a newer remote version: confirm only then does the title append the update notice.
4. Launch a second time within six hours after a successful sync: confirm the log reports the local-cache skip and no full CDTB download occurs.
5. Click `Sync CDTB now`: confirm it forces a refresh despite a fresh cache marker.
6. Run the three relevant test modules on Windows with the bundled interpreter, then test a representative WAD extraction against known expected hashes.

## Working constraints

- Keep the existing GUI responsive; network sync and expensive work belong on worker threads.
- Do not reintroduce permanent timing/profiling instrumentation unless explicitly requested.
- Do not claim performance gains without a repeatable benchmark.
- Do not merge into `ritobin-update` without the user's explicit instruction.
