# LtMAO — Claude handoff

## Repository state

- Repository: `BACKSTAB44/LtMAO`
- Working branch: `hash-helper-optimization`
- Production/base branch: `ritobin-update`
- Base commit: `17a65ad9d3c4e821cfec4adb7707b70c6f1a6cce`
- The feature branch is based directly on that production commit. Check the live branch comparison for the current ahead/behind count; this document intentionally avoids a hard-coded count that becomes stale with each handoff edit.
- `ritobin-update` has not been modified. Keep further work isolated on `hash-helper-optimization` unless explicitly asked otherwise.
- Use the live feature-branch HEAD; do not rely on commit hashes from older handoff notes.

## Goals and user feedback

This branch improves CDTB hash synchronization and WAD hash extraction while keeping LtMAO responsive. The user confirmed that hash operations are now faster. They also asked to remove elapsed-time tracking, show the local version in the initial title bar frame, and add a manual **Update Hashes** button.

No performance benchmark was run by the assistant. The user's report that hashes are faster is qualitative feedback, not a measured speedup.

## Changes relative to `ritobin-update`

Nine paths differ from the base, including this handoff document:

1. `src/LtMAO/hash_helper.py`
2. `src/LtMAO/pyRitoFile/bin_hash_extract.py`
3. `src/LtMAO/pyRitoFile/wad.py`
4. `src/LtMAO/qtGUI/__init__.py`
5. `src/LtMAO/qtGUI/control.py`
6. `tests/test_hash_extraction_fastpath.py` (new)
7. `tests/test_hash_sync_cache.py` (new)
8. `tests/test_wad_tool.py` (modified)
9. `CLAUDE_HANDOFF.md` (this document)

### 1. BIN hash extraction fast path — `bin_hash_extract.py`

- `_scan_mode()` tries the common 4-byte `Hash` layout first.
- The recursive `resolve_object_body_hash_widths()` fallback is only used when the narrow scan cannot produce a valid result.
- Candidate game paths are collected in an entry-local map, so failed narrow scans cannot leak false-positive or misaligned strings into the result.
- Tests cover the common narrow path (resolver not called) and a wide-hash layout (resolver used as fallback).

### 2. WAD extraction and CDTB synchronization — `hash_helper.py`

#### WAD hash extraction

- Added `_unique_wad_payloads(chunks)` to skip repeated WAD entries that point to the same payload. The identity is `(offset, compressed_size, decompressed_size, compression_type, extension)`; extension remains part of the key because it affects parser selection.
- WAD candidate work is processed in batches with per-batch maps and a small worker budget.
- The low-allocation BIN hash extraction path is used for BIN payloads.
- Extraction summaries retain useful counts (candidate chunks, duplicates skipped, direct assets, recovery scans, BIN/SKN/SKL/unknown counts, and decompressed MiB), but no elapsed-time measurements.

#### CDTB data source and sync

- The six tables synced are `hashes.binentries.txt`, `hashes.binhashes.txt`, `hashes.bintypes.txt`, `hashes.binfields.txt`, `hashes.game.txt`, and `hashes.lcu.txt`.
- The remote URL is the CommunityDragon CDN mirror for the `CommunityDragon/Data` repository's `hashes/lol` data.
- `requests` is imported lazily inside sync workers, not during normal module import.
- Downloads use streamed responses, a `(10, 60)` timeout, and context-managed responses.
- Conditional GET sends saved ETags. A valid HTTP 304 leaves an unchanged local file untouched.
- HTTP 200 downloads are written to `.download.tmp` and only replace the old table after a successful transfer. The temporary download is compared byte-for-byte with an existing local table: identical bytes are discarded without replacing the file; different bytes replace it atomically and count as an actual update.
- `sync_all(force=False)` uses a six-hour local cache only when all expected tables exist and the cache fingerprints still match.
- `sync_all(force=True)` bypasses that six-hour cache but still uses valid ETags to avoid downloading unchanged tables.

#### Manual edits to `etag.json` now invalidate the cache

- The sync marker stores a SHA-256 fingerprint of the exact `etag.json` bytes.
- At startup, the current ETag file is fingerprinted and compared with the successful-sync marker.
- Renaming/removing an ETag key, changing a value, deleting the file, or making the JSON invalid prevents the six-hour skip. A fresh remote check then runs; invalid/missing ETag data is handled without aborting startup.
- This specifically fixes the case where manually renaming an ETag entry previously had no effect because the recent-sync marker short-circuited before `etag.json` was read.

#### Local CDTB `.txt` changes now invalidate the cache

- `CDTBHashes.local_txt_signatures()` walks the CDTB hash folder and records a cheap signature for every local `.txt` file: relative path, size, modification time, and change/creation time in nanoseconds.
- The signatures are metadata-only; they do not read or hash the huge table contents on every application launch.
- The successful-sync marker stores this signature list. Any changed, removed, added, or renamed local `.txt` file causes a remote check instead of the six-hour early return.
- When one of the six known CDTB tables differs from its saved signature, only that table's ETag is removed before syncing. Its request is therefore unconditional and downloads the CommunityDragon copy, instead of accepting a 304 that would leave a manually edited local table in place. The other tables retain their ETags and can return 304.
- After all six sync requests succeed, the marker is atomically updated with the new ETag fingerprint and current local `.txt` signatures. If sync fails, the previous successful marker is not advanced.

#### Logging and timing

- Removed `time.perf_counter()` and elapsed-duration output from hash syncing and extraction. `time.time()` remains only for checking the age of the six-hour cache.
- A manual check reports `hash_helper: Hashes are already up to date.` when the remote recheck finds no content difference, including an unconditional response whose bytes match the local table.
- A changed table is reported through the normal sync/download messages.
- Progress messages approximately every MiB remain during actual downloads; they are not elapsed-time profiling.

### 3. WAD reader and hash lookup — `wad.py`

- WAD chunk TOCs are read as one bulk byte block and decoded with `struct.Struct.iter_unpack()`, instead of issuing multiple small reads per field per chunk.
- Packed layouts:
  - v1: `<QIIIB?H`
  - v2/v3: `<QIIIB?HQ`
- Extension detection uses fast set membership for common simple extensions and a tuple for compound extensions such as `template.html` and `min.js`; legacy suffix matching remains as fallback.
- `WAD.un_hash()` uses direct game/LCU lookups. LCU priority is preserved ahead of game, matching the existing hash-table lookup order. Unknown hashes remain unchanged.

### 4. GUI startup and hash controls — `qtGUI/__init__.py`, `qtGUI/control.py`

#### Initial title version

- `read_local_version()` reads the local `version` file.
- `build_main_window()` reads and stores the version before building the title bar.
- The first main-window frame therefore displays `LtMAO-ritobin-update V<local-version>`; it no longer waits for the asynchronous online version check to append the local version.
- The background version check still updates the title if it finds a newer remote version.

#### New title-bar button

- Added **`🟡 Update Hashes`** immediately to the left of the existing **`🟣 Tray`** button.
- Clicking it calls `CDTBHashes.sync_all(force=True, report_up_to_date=True)` on a `SafeThread`, so network checks and downloads do not block the GUI.
- The button is disabled while the worker is running and re-enabled through a queued Qt signal on the GUI thread.
- It checks the remote CommunityDragon data even when the six-hour startup cache is fresh. If the recheck finds no content difference, the console reports `Hashes are already up to date.`

#### Manual sync control

- The title-bar `🟡 Update Hashes` button is the only manual CDTB sync control. The duplicate `🔄 Sync CDTB now` button was removed from the hash-helper page.

### 5. Tests added/modified

`tests/test_hash_extraction_fastpath.py`:
- Common BIN layout avoids the recursive width resolver.
- Wide layout invokes the resolver fallback.
- Duplicate payload identities are removed, while same offsets with different extensions are retained.

`tests/test_hash_sync_cache.py`:
- Recent valid sync marker skips network requests.
- Manual ETag rename invalidates the cache.
- Missing ETag file invalidates the cache.
- Invalid ETag JSON triggers a refresh instead of aborting.
- Editing a known local table clears only that table's ETag so it is rechecked unconditionally. Identical downloaded bytes are not counted as an update; different bytes replace the local file.
- Adding/changing another local CDTB `.txt` invalidates the cached check.
- Unconditional same-byte responses are treated as up to date; responses with different bytes are recorded as actual updates.
- Forced refresh bypasses the recent marker.
- A missing table forces refresh.

`tests/test_wad_tool.py`:
- Bulk WAD v1/v2/v3 TOC decoding and checksum handling.
- Common, compound, and legacy extension cases.
- LCU-first lookup, game-table fallback, and preservation of unknown hashes.

**Validation status:** The assistant has not executed these tests in the user's bundled Windows runtime. No measured performance benchmark has been run. Run the relevant test modules and exercise the GUI on Windows before merging.

## Suggested Windows verification

1. Launch the app and confirm the local version is already present on the first visible main-window frame.
2. Confirm **Update Hashes** appears immediately to the left of **Tray** with the yellow marker.
3. Click **Update Hashes** with no remote changes; expect `Hashes are already up to date.` and verify the window remains responsive.
4. Edit or rename an entry in `pref/hashes/cdtb_hashes/etag.json`, relaunch, and confirm the six-hour cache is bypassed.
5. Edit a known CDTB table such as `hashes.game.txt`, relaunch, and confirm that table is downloaded again while unchanged tables use ETags.
6. Add or remove a `.txt` file in the CDTB hash folder and confirm the cached check is invalidated.
7. Launch within six hours without editing any cache files; confirm the local-cache skip occurs.
8. Run the three relevant test modules with the bundled interpreter and test a representative WAD extraction against known expected hashes.

## Working constraints

- Keep network and heavy extraction work off the GUI thread.
- Do not reintroduce permanent timing/profiling instrumentation unless explicitly requested.
- Do not claim speedups as measured without repeatable benchmarks.
- Do not merge into `ritobin-update` without the user's explicit instruction.
