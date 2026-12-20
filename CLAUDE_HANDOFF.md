# LtMAO — Claude handoff

## Repository state

- Repository: `BACKSTAB44/LtMAO`
- Working branch: `hash-helper-optimization`
- Production/base branch: `ritobin-update`
- Base commit: `17a65ad9d3c4e821cfec4adb7707b70c6f1a6cce`
- Current code/test HEAD before this handoff refresh: `17dfb4e682002d70292b1097fc2dfc5dd0eec602`
- Branch comparison before this handoff refresh: 30 commits ahead, 0 behind `ritobin-update`.
- The branch is based directly on the production branch baseline. `ritobin-update` has not been modified.
- Continue on `hash-helper-optimization`; do not merge unless the user explicitly asks.

## Goal and user feedback

This branch contains hash-sync and WAD/BIN extraction optimizations, plus GUI improvements. The user has confirmed that hashes are faster in their environment. They also asked to remove unnecessary elapsed-time tracking. Do not describe the speedup as benchmarked: no repeatable benchmark was run by the assistant.

## Changed paths relative to `ritobin-update`

1. `src/LtMAO/hash_helper.py`
2. `src/LtMAO/pyRitoFile/bin_hash_extract.py`
3. `src/LtMAO/pyRitoFile/wad.py`
4. `src/LtMAO/qtGUI/__init__.py`
5. `src/LtMAO/qtGUI/control.py`
6. `tests/test_hash_extraction_fastpath.py` (new)
7. `tests/test_hash_sync_cache.py` (new)
8. `tests/test_wad_tool.py` (modified)
9. `CLAUDE_HANDOFF.md` (this handoff)

## 1. BIN hash extraction fast path

File: `src/LtMAO/pyRitoFile/bin_hash_extract.py`

- `_scan_mode()` tries the common 4-byte `Hash` layout first.
- The more expensive recursive `resolve_object_body_hash_widths()` fallback is used only when the narrow scan does not find a valid result.
- Candidate game paths are held in an entry-local map, so failed narrow scans cannot leak misaligned strings or false positives into the final output.
- Tests cover the normal narrow path (resolver not called) and the wide-hash fallback.

## 2. WAD extraction and reader optimizations

Files: `src/LtMAO/hash_helper.py`, `src/LtMAO/pyRitoFile/wad.py`

- Added `_unique_wad_payloads(chunks)` to skip repeated WAD entries that point at the same payload. Identity is `(offset, compressed_size, decompressed_size, compression_type, extension)`; extension is retained because it affects parser selection.
- WAD candidates are processed in batches, with local per-batch maps and a bounded worker count.
- BIN payloads use the low-allocation BIN walker, with the regular reader as a recovery fallback.
- WAD chunk TOCs are read as one byte block and decoded with `struct.Struct.iter_unpack()` instead of multiple small reads per field.
- Added packed TOC layouts: v1 `<QIIIB?H`, v2/v3 `<QIIIB?HQ`.
- Common extension matching uses sets/tuples for simple and compound extensions; legacy suffix matching remains as fallback.
- `WAD.un_hash()` performs direct lookups and preserves priority: LCU first, then game. Unknown hashes remain untouched.
- Extraction logs retain counts and decompressed MiB, but do not track elapsed time.

## 3. CDTB hash synchronization

File: `src/LtMAO/hash_helper.py`

### Network and file handling

- `requests` is imported inside the sync worker, avoiding its import cost during normal GUI/module initialization.
- Downloads are streamed; responses are closed with a context manager and use timeout `(10, 60)`.
- ETags enable conditional requests. A valid HTTP 304 keeps the existing local file; changed or unvalidated files are downloaded.
- HTTP 200 downloads go to `.download.tmp` and replace the destination only after a successful transfer.
- ETag metadata is saved atomically to `etag.json`.
- The six expected upstream tables are `ALL_HASHES`: four BIN tables plus `hashes.game.txt` and `hashes.lcu.txt`.
- The remote source is CommunityDragon Data at `https://raw.communitydragon.org/data/hashes/lol/`.

### Six-hour cache and local-edit detection

- Normal startup uses a six-hour cache (`CDTB_SYNC_INTERVAL_SECONDS = 6 * 60 * 60`) only when all six expected files exist and both the ETag metadata and local table signatures match the successful-sync marker.
- The marker is JSON and contains:
  - `synced_at`
  - `etag_sha256` — SHA-256 of the saved `etag.json` bytes
  - `txt_files` — metadata signatures for every local `.txt` file under the CDTB directory
- Each text-file signature stores relative path, size, `mtime_ns`, and `ctime_ns`. This is a cheap metadata scan; it does not reread/hash the 223 MB game table on every launch.
- Editing, renaming, or deleting entries in `etag.json` invalidates the cache and triggers a new remote check. Removing/renaming a known table's ETag means its request has no `If-None-Match` validator, so that table is downloaded again.
- Editing a known local CDTB table invalidates the cache and clears that table's ETag in memory for that sync. This is important: it forces a full response for that table rather than allowing a 304 to leave the local edit in place. The server copy replaces the modified local file.
- Adding/changing another local `.txt` file also invalidates the cache and rechecks the six supported upstream tables. Only the six names in `ALL_HASHES` are downloaded from CommunityDragon by this sync path.
- Missing tables, missing/invalid ETag JSON, a missing/stale marker, or `force=True` trigger a check.
- The marker is rewritten only when all six syncs succeed. Partial failures do not refresh the cache.
- `sync_all(force=False)` is the normal cached path. `sync_all(force=True)` bypasses the six-hour cache but still uses valid ETags for unchanged files.

### Download log context from the user

The user's original first-sync log showed all six files downloading with HTTP 200. `hashes.game.txt` was about 223 MB and took approximately 37.5 seconds; all six syncs completed in about 37.7 seconds. This was the initial full download, not overhead from elapsed-time tracking. The branch still emits approximate per-MiB progress messages during an actual download.

### Timing

- Removed `time.perf_counter()` and elapsed-time output from `hash_helper.py`.
- `time.time()` remains only for the six-hour cache age and marker timestamp, not performance profiling.

## 4. GUI changes

Files: `src/LtMAO/qtGUI/__init__.py`, `src/LtMAO/qtGUI/control.py`

### Initial title-bar version

- The local `version` file is read before constructing the title bar.
- The first visible main-window frame includes `LtMAO-ritobin-update V<local-version>` rather than showing the app name first and appending the version later.
- The asynchronous online version check remains in the background and only changes the title when a newer remote version is found.

### Update Hashes title-bar button

- Added `🟡 Update Hashes` to the title bar, immediately to the left of `🟣 Tray`.
- Clicking it runs `CDTBHashes.sync_all(force=True, report_up_to_date=True)` in a `SafeThread`, so network activity does not block the GUI.
- The button is disabled while its worker runs and re-enabled through a Qt queued signal on the GUI thread.
- It checks CommunityDragon using ETags: unchanged tables return 304 and stay local; changed/unvalidated tables download.
- When no table is downloaded, the console logs exactly: `hash_helper: Hashes are already up to date.`
- When tables are downloaded, the normal sync completion output is used.
- The existing `🔄 Sync CDTB now` button remains on the hash-helper tool page and continues to force a sync.

## 5. Tests added/modified

- `tests/test_hash_extraction_fastpath.py`:
  - common narrow BIN layout avoids the recursive resolver;
  - wide layout uses the recovery resolver;
  - identical WAD payloads are deduplicated while differing extensions remain distinct.
- `tests/test_hash_sync_cache.py`:
  - fresh successful cache skips network requests;
  - renamed, missing, and malformed ETag metadata invalidate the cache;
  - editing a known local CDTB table clears its ETag so it is downloaded again;
  - adding another local `.txt` file invalidates the cache;
  - force refresh bypasses the cache;
  - missing expected tables force a refresh.
- `tests/test_wad_tool.py`:
  - bulk v1/v2/v3 TOC decoding and checksum behavior;
  - common, compound, and legacy extension matching;
  - LCU-first lookup, game-table fallback, and unknown-hash preservation.

## Validation status

The tests have been authored and updated, but were not executed in the assistant environment or the user's Windows runtime. No GitHub Actions workflows are configured in this repository, so there is no CI result to report. Do not claim the tests pass. Run the relevant modules with the bundled Windows interpreter (`cpy/python.exe`) before merging.

Recommended verification:
1. Start normally with a valid recent marker and unchanged files; confirm the six-hour cache skips requests.
2. Rename/delete a known key in `etag.json`; confirm startup sync runs and requests the table whose validator is missing.
3. Edit `hashes.game.txt` locally; confirm the next sync downloads the server version rather than accepting a 304.
4. Click `🟡 Update Hashes` with no upstream changes; confirm the exact “Hashes are already up to date” console message.
5. Click it when upstream has changed; confirm only changed tables are downloaded and the UI remains responsive.
6. Run `tests/test_hash_sync_cache.py`, `tests/test_hash_extraction_fastpath.py`, and `tests/test_wad_tool.py`; then validate WAD extraction against known expected mappings.

## Working constraints

- Keep network sync, directory scans, and extraction off the GUI thread.
- Do not reintroduce permanent elapsed-time instrumentation unless explicitly requested.
- The user prefers practical changes and honest reporting; do not claim measured speedups or passing tests without evidence.
- Keep all ongoing work on `hash-helper-optimization`; do not alter `ritobin-update` without explicit instruction.
