# LtMAO — Claude handoff

## Repository state

- Repository: `BACKSTAB44/LtMAO`
- Working branch: `hash-helper-optimization`
- Production/base branch: `ritobin-update`
- Base commit: `17a65ad9d3c4e821cfec4adb7707b70c6f1a6cce`
- The implementation audit was completed on the current source tree before this handoff-only update. Use the live `hash-helper-optimization` HEAD as the source of truth rather than pinning a commit from an earlier handoff revision.
- The branch is based directly on `ritobin-update` with no production-branch edits. Recheck the live branch comparison before further work because this handoff document is committed separately.
- Production branch was not modified. Continue work on `hash-helper-optimization` unless explicitly asked otherwise.

## User priorities and feedback

The task is to make hash synchronization and extraction faster without introducing incorrect hash mappings, cache bugs, thread races, or GUI stalls. The user reports that hash operations are now faster; this is qualitative feedback, not a measured benchmark result.

User also asked to:
- remove elapsed-time profiling that was not needed;
- show the local app version in the first visible main-window frame;
- add one clear manual hash update button in the title bar;
- remove the duplicate sync button from the hash-helper tab;
- ensure manually edited ETags or CDTB text files invalidate the local cache.

Do not reintroduce permanent elapsed-time instrumentation unless explicitly requested.

## Current changed paths relative to `ritobin-update`

1. `src/LtMAO/hash_helper.py`
2. `src/LtMAO/pyRitoFile/bin_hash_extract.py`
3. `src/LtMAO/pyRitoFile/wad.py`
4. `src/LtMAO/bnk_tool.py`
5. `src/LtMAO/qtGUI/__init__.py`
6. `src/LtMAO/qtGUI/control.py`
7. `src/LtMAO/qtGUI/helper.py`
8. `src/LtMAO/qtGUI/log.py`
9. `src/gui.py`
10. `.github/workflows/python-checks.yml`
11. `.github/requirements-test.txt`
12. `tests/test_hash_extraction_fastpath.py`
13. `tests/test_hash_sync_cache.py`
14. `tests/test_safe_thread.py`
15. `tests/test_wad_tool.py`
16. `tests/test_bnk_tool_wpk.py`
17. `scripts/ci_validate_resources.py`
18. `CLAUDE_HANDOFF.md` (this document)

## Implementation summary

### 1. BIN hash extraction fast path — `src/LtMAO/pyRitoFile/bin_hash_extract.py`

- The low-allocation BIN scanner tries the common 4-byte Hash layout first.
- The recursive `resolve_object_body_hash_widths()` logic is used only if the narrow scan fails.
- Candidate game paths and relevant entry mapping state are local to each attempt. A failed/misaligned narrow scan cannot leak false-positive paths into the final map.
- The wider-hash fallback remains available for compatible files.

### 2. WAD and direct-file hash extraction — `src/LtMAO/hash_helper.py`

- Added `_unique_wad_payloads(chunks)` to skip repeated WAD records that point to the same payload. The identity includes offset, compressed size, decompressed size, compression type, and extension.
- WAD candidate chunks are processed in batches using thread-local file streams, small worker budgets, and per-batch output maps.
- Direct BIN/SKN/SKL file extraction is also batched.
- Batch results now merge in original input order rather than completion order. This preserves deterministic “later input mapping wins” behavior when two assets produce the same hash key. The reorder window is bounded by worker count, preventing completed results from accumulating without limit behind a slow early batch.
- BIN parsing uses the low-allocation fast path, with the normal compatibility reader/recovery path retained as fallback.
- Extraction logs keep useful counts (WAD candidates, duplicate payloads skipped, direct assets, recovery scans, BIN/SKN/SKL/unknown counts, decompressed MiB) but no elapsed durations.

### 3. CDTB hash synchronization and cache — `src/LtMAO/hash_helper.py`

#### Download behavior

- The six remote tables are the four BIN tables plus `hashes.game.txt` and `hashes.lcu.txt`.
- The download URL is the CommunityDragon Data hash mirror used by the project: `https://raw.communitydragon.org/data/hashes/lol/<filename>`.
- `requests` is imported lazily inside the sync worker.
- HTTP requests stream with timeout `(10, 60)` and close through a response context manager.
- ETags are used for conditional requests. A valid 304 is accepted only when the corresponding local file exists.
- Unexpected non-200/non-304 statuses are rejected. A 304 without a local table is an error and cannot create an empty file.
- Downloaded content is written to `.download.tmp`. The old table is replaced only after the complete response is written.
- `_files_equal()` compares files byte-for-byte in 1 MiB blocks. It avoids `filecmp`'s shared stat cache and avoids replacing a local file when a forced/unconditional 200 response contains identical bytes.
- Changed file names are tracked only when downloaded bytes actually differ; this is used by the manual button's “already up to date” message.
- A missing remote ETag drops any stale local validator before transfer, so a failed transfer is retried unconditionally.
- ETag JSON is sanitized before use: only known table names and non-empty ASCII string values without CR/LF are accepted. Malformed JSON or malformed entries cannot become invalid HTTP headers.

#### Six-hour cache and invalidation

- Normal startup uses a six-hour local cache only when all six local table files exist and both the ETag fingerprint and all local CDTB `.txt` signatures match the successful-sync marker.
- The ETag fingerprint is SHA-256 of the exact `etag.json` bytes. Renaming/removing keys, changing values, deleting the file, malformed JSON, or changing formatting invalidates the cached skip.
- `local_txt_signatures()` tracks every `.txt` file under the CDTB directory by relative path, size, modification time, and change/creation time in nanoseconds. It does not read or hash the large table contents on each launch.
- Adding, removing, renaming, or editing any local CDTB `.txt` invalidates the six-hour skip.
- For an edited/removed/renamed known table, its ETag is cleared before the next request. This forces an unconditional download and prevents a 304 from leaving a manually edited local table untouched. Unchanged tables keep their ETags.
- Older releases stored only a timestamp in `.sync-complete`, with no local-file snapshot. On the first run after upgrading from that format, all six validators are cleared for one unconditional verification. The new metadata snapshot is then saved.
- Every sync attempt persists the current ETag/file snapshot. The marker receives a valid timestamp only when all six table requests succeed. A failed or partial sync gets `synced_at: 0`, so the next startup retries instead of trusting an older successful marker.
- Partial first-upgrade failures preserve validators learned by successful requests while failed tables remain without validators and are retried unconditionally. This avoids downloading every table again on every retry.

### 4. WAD reader and hash lookup — `src/LtMAO/pyRitoFile/wad.py`

- WAD chunk TOCs are read as a single block and decoded using `Struct.iter_unpack()`.
- Struct layouts are `<QIIIB?H` for v1 and `<QIIIB?HQ` for v2/v3.
- Before bulk reading, the reader verifies the declared chunk count can fit in the remaining file bytes. Truncated/malformed TOCs fail cleanly without a huge speculative read.
- Common extensions use fast set membership; compound extensions `template.html` and `min.js` are checked explicitly, with legacy suffix matching retained as fallback.
- `WAD.un_hash()` performs direct LCU-then-game table lookups, preserving the original LCU priority.
- If a chunk already contains a readable path rather than a hash-table key, it remains unchanged and extension inference still runs. This preserves the old behavior.

### BNK folder repacking fix — `src/LtMAO/bnk_tool.py`

- `bnk2dir()` saves the source BNK's complete raw BKHD section as `.bkhd` in the unpacked folder.
- Fixed `dir2bnk()`, which incorrectly referenced `self.audio_path` even though it is a module-level function and has no `self`.
- Repacking now reads the saved `.bkhd` chunk, writes the rebuilt WEM data, then restores the exact original BKHD bytes with the existing `BankHelper.set_bkhd_chunk()` helper.
- Folders without a saved `.bkhd` still use the BNK writer's existing default header behavior.

### 5. GUI title bar and worker lifecycle

#### `src/LtMAO/qtGUI/__init__.py`

- Local version is read before title-bar construction, so the first visible main-window frame already shows `LtMAO-ritobin-update V<version>`.
- The asynchronous online version check still updates the title if a newer remote version exists.
- The only manual sync button is the yellow **`🟡 Update Hashes`** button immediately to the left of **`🟣 Tray`**.
- It runs `CDTBHashes.sync_all(force=True, report_up_to_date=True)` in a worker thread, so it bypasses the six-hour cache but still uses ETags to avoid unnecessary large downloads.
- When no table content changes, the console prints `hash_helper: Hashes are already up to date.`
- The button is disabled during work and re-enabled through a queued Qt signal after the worker slot is actually released.
- The duplicate `🔄 Sync CDTB now` button was removed from the hash-helper tab.

#### `src/LtMAO/qtGUI/helper.py`

- `SafeThread.start()` now reserves thread names under a lock, preventing simultaneous callers from starting duplicate workers.
- It returns a boolean indicating whether a worker was started.
- Optional `on_finished` callbacks run after the thread slot is released. The title-bar hash button uses this ordering to avoid a narrow re-click race that could leave the button disabled.
- Existing callers continue using the two-argument form.

#### `src/LtMAO/qtGUI/control.py`

- Changing the CDTB hash folder now updates `local_dir`, `etag_path`, and `sync_marker_path` together and clears the in-memory ETag map.
- CDTB folder changes acquire the same sync lock non-blockingly. If a sync is active, the GUI warns the user rather than changing paths while worker threads are reading/writing them.
- The old tab-level `Sync CDTB now` button is absent.
- The Changelog page displays `pref/changelog.txt` immediately when available, then starts a background refresh only when the page is opened. It no longer triggers a network request on every application launch.

#### Splash removal and launch-path simplification — `qtGUI/__init__.py`, `qtGUI/log.py`, `src/gui.py`

- Removed the entire `FastSplash` widget, splash construction/painting, splash log bridge, splash-only theme-path entry, and `qtGUI: Finish: Build splash screen.` message.
- Removed the pre-window `on_splash` callback. The app now enters the Qt event loop and schedules main-window construction directly with `QTimer.singleShot(0, ...)`, preserving deferred control imports and startup error reporting.
- Removed the splash-only logging bridge and the pre-GUI startup-log deque/replay path. Hash sync now starts after the main window is visible, so hash logs go directly to the normal GUI log.
- `hash_helper.init()` now runs inside the background startup-sync worker instead of before the GUI is built. Page builders still call it as needed.
- Removed the standalone `warm_requests_in_background` thread. Requests is still imported lazily by the worker that needs it (version check, hash sync, or changelog refresh).
- The Changelog fetch is lazy: cached content is shown immediately on first open, and the latest version downloads in the background only if the user visits that page.
- Shortcut setup now checks whether the root `LtMAO.lnk` already exists before importing `winLT`. The previous shortcut method only created a link when missing, so skipping that module import on normal launches preserves behavior.
- Changed the unchanged-table log from `Sync hash (unchanged)` to `Sync hash`.
- The splash used `res/themes/raora/appicon.ico`, but that same icon is still used by the main window, taskbar, tray and launch shortcut. Keep the image; only its splash use was removed.

## Regression tests added/expanded

### `tests/test_bnk_tool_wpk.py` — 3 tests

- Existing WPK save-as test preserves imported version, WEM order, alignment, and payloads.
- Existing folder round-trip test preserves WPK version, WEM ordering, and payload data.
- New BNK folder round-trip test verifies the exact original raw BKHD chunk, including its version and bank ID, is restored when repacking.

### `tests/test_hash_extraction_fastpath.py` — 4 tests

- Common/narrow BIN objects do not invoke the recursive width resolver.
- Wide-hash objects invoke the fallback.
- Out-of-order batch completion still merges in input order.
- Exact duplicate WAD payloads are skipped, but different extensions are retained.

### `tests/test_hash_sync_cache.py` — 16 tests

Covers:
- valid six-hour cache skip;
- legacy marker migration and unconditional verification;
- partial legacy migration recovery;
- manual ETag rename, deletion, malformed JSON, and malformed value;
- same-size local table edit invalidation;
- added local CDTB `.txt` invalidation;
- 304 without a local file;
- identical-byte and changed-byte downloads;
- server response without ETag;
- failed refresh retry;
- force refresh and missing-table refresh.

### `tests/test_safe_thread.py` — 1 test

- Confirms a thread name remains reserved while work is active and the completion callback runs only after the slot is released.

### `tests/test_wad_tool.py`

- Covers bulk v1/v2/v3 TOC parsing and rejects truncated TOCs before bulk reading.
- Covers common/compound extension fast-path cases.
- Covers extension inference for already-unhashed paths.
- Covers LCU priority and preservation of unknown hashes.
- Existing WAD round-trip/threaded extraction tests remain in the module.

## Full repository CI

Workflow: `.github/workflows/python-checks.yml` — **Full repository checks**, triggered on push, pull request, and manual dispatch.

### Windows/Python job

- Python 3.13 on `windows-latest`, with test/lint dependencies pinned in `.github/requirements-test.txt`.
- `compileall` on all first-party Python directories: `src`, `tests`, and `scripts`. The embedded `cpy/` runtime is intentionally excluded because it is a vendored interpreter and third-party package tree.
- Ruff checks undefined and uninitialized names (`F821,F822,F823`) across all first-party Python files. Python syntax is independently checked by `compileall`. This deliberately avoids imposing unrelated legacy style cleanup across the codebase.
- `scripts/ci_validate_resources.py` parses every non-vendored JSON/JSON.GZ, XML, XSD, Wwise `.wwu`/`.wproj`, and TOML/Cargo.lock resource.
- `pip check` validates the installed Python dependency graph.
- `unittest discover` runs every `tests/test_*.py` module, not only the hash-related tests.

### Rust native-helper job

- Uses stable Rust on `windows-latest`.
- `cargo check --locked` compiles/checks the native BIN helper source using the committed Cargo.lock.
- A formatting gate was initially added, but the existing `main.rs` is not rustfmt-clean. The gate was removed rather than making a large style-only rewrite; compilation remains mandatory.

### Coverage boundaries

- Maya `.mel` scripts are included in the repository inventory but cannot be executed/compiled without Autodesk Maya, which is not installed on a standard GitHub runner.
- Prebuilt DLL/EXE/PYD binaries and image/media files are runtime artifacts; they are not meaningfully syntax-linted. Resource parsing validates the supported structured text formats.
- The CI workflow itself is validated by GitHub's workflow parser when the workflow is accepted and executed.
- This CI does not execute the full GUI interactively or benchmark startup time. Those still need a Windows application test.

## Validation status and remaining caveats

- Full repository workflow run [#18](https://github.com/BACKSTAB44/LtMAO/actions/runs/50647776894) on commit `8e3d8d2bf9` completed successfully on 2026-12-20.
- Python job passed compileall, Ruff (`F821,F822,F823`), structured-resource validation, `pip check`, and the complete unittest suite: **91 tests run, 1 skipped, 0 failures**. The new BNK BKHD round-trip test passed.
- Rust job passed `cargo check --locked` for `res/tools/ritoshark-bin2py`.
- The earlier full workflow attempts (#14 on `5faeab0e5a` and #15 on `64c4d0c2f8`) each failed both jobs for two configuration/code issues: Ruff's broad `E4,E7` selection flagged 193 legacy style findings, and rustfmt rejected existing formatting in `main.rs`. The Ruff output also identified the real undefined `self.audio_path` in `dir2bnk()`; the source now reads and restores the saved `.bkhd` chunk, with a regression test.
- Intermediate workflow runs #16 and #17 were triggered by the separate code/test commits before the workflow correction was committed. They used the previous lint/format gates. Run #18 is the authoritative result for the corrected workflow and latest code at that point.
- The assistant has not run tests inside the user's locally bundled `cpy` runtime.
- No benchmark was run; do not report measured performance gains without repeatable measurements.
- The splash removal, lazy changelog update, deferred shortcut setup and hash-sync-on-shown startup path still need the user's Windows GUI smoke test.

Recommended local validation from the repository root:

```powershell
.\cpy\python.exe -m unittest discover -s tests -p "test_hash_*.py"
.\cpy\python.exe -m unittest discover -s tests -p "test_safe_thread.py"
.\cpy\python.exe -m unittest discover -s tests -p "test_wad_tool.py"
```

Then launch LtMAO on Windows and verify:
1. The local version is present on the first visible main-window frame.
2. **Update Hashes** is immediately left of **Tray** and is the only manual sync button.
3. A no-change manual check prints `Hashes are already up to date.`
4. Editing/renaming `etag.json` invalidates the cache.
5. Editing `hashes.game.txt` with same-size content forces that table to be downloaded again.
6. Editing/adding/removing any CDTB `.txt` invalidates the local skip.
7. A failed/partial refresh is retried on the next launch.
8. Changing the CDTB folder updates its ETag/marker paths and is refused during an active sync.
9. Representative large WAD extraction still produces expected hashes, including duplicate-payload cases.

## GitHub Language statistics note

- The source tree contains non-Python feature code and supporting resources, including `res/tools/ritoshark-bin2py/src/main.rs` (source for the bundled native BIN helper), six Maya `.mel` scripts under `src/LtMAO/lemon3d/lemon_maya`, Wwise `.wwu` work units and the `.wproj`, and Wwise XML/XSD/JSON schemas.
- The repo also contains required runtime assets and binaries: bundled Python extensions/DLLs, Wwise tools/libraries, texture/audio helper executables, theme images, and the app icon.
- No obvious "Other" files were identified as disposable startup baggage. These files support app features, external tool execution, or rebuilding/debugging bundled helpers. Do not delete them just to alter the language percentage.
- The shared `res/themes/raora/appicon.ico` remains necessary for the main window/taskbar, system tray, and launcher shortcut; only its splash-screen use was removed.
- The exact 1.5% breakdown was not independently resolved to individual file paths. GitHub Linguist calculates language statistics from detected programming/markup source bytes and excludes binary, vendored, generated, documentation, and data/prose files by default; the tree's non-Python file list alone is not enough to assert that every item contributes to "Other".

## Working constraints

- Keep network requests and extraction work off the GUI thread.
- Preserve hash mappings, WAD behavior, and source priority.
- Do not reintroduce permanent timing/profiling instrumentation unless explicitly requested.
- Do not claim speedups as measured without repeatable benchmarks.
- Do not merge into `ritobin-update` without the user's explicit instruction.
