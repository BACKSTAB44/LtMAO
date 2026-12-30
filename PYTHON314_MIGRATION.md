# Python 3.14 migration notes

This branch upgrades the embedded Windows runtime from CPython 3.13 to CPython 3.14.11 x64. It is a migration branch only; it must not change `nxt` until the full build, application, GUI, and launcher checks have passed.

## Runtime invariants

- Use the regular GIL-enabled CPython build. Do not switch to the free-threaded build.
- Keep the experimental JIT disabled.
- Keep the embeddable runtime isolated through `cpy/python314._pth`.
- Install all application dependencies into `cpy/Lib/site-packages` with the pinned versions in `requirements-python314-runtime.txt`.
- Rebuild native extensions for CPython 3.14. Do not reuse CPython 3.13 binaries for the embedded application.

The official Windows embeddable distribution supplies `python314.dll`, `python3.dll`, `python.exe`, and `pythonw.exe`; it does not include pip. The build therefore uses the runner's Python 3.14 pip to install pinned packages into the target `cpy` directory.

## Windows support floor

CPython 3.14 supports Windows 10 and newer; CPython 3.13 supported Windows 8.1 and newer. This branch therefore raises the official Windows minimum to Windows 10. Windows 10 x64 is within the supported range, but this migration must not be merged without acknowledging the loss of Windows 8.1 support if LtMAO previously intended to support it.

## Compatibility differences to keep in mind

### Deferred annotation evaluation (PEP 649/749)

Python 3.14 normally evaluates annotations lazily when accessed, rather than eagerly when a function, class, or module is defined. Ordinary type annotations generally need no source changes, but libraries that inspect annotations at runtime may observe different behavior. The verifier audits application source for `__annotations__`, `get_type_hints`, and `get_annotations`; the current audit has not identified a use requiring a compatibility change. Use `annotationlib` when code needs to explicitly choose an annotation format.

### Control flow leaving `finally` (PEP 765)

Python 3.14 emits a `SyntaxWarning` when `return`, `break`, or `continue` exits a `finally` block. This pattern can silently discard an earlier exception or return value. The migration compile pass treats `SyntaxWarning` as an error, so any occurrence in application sources fails verification instead of being missed in CI.

### `functools.partial` descriptor behavior

In Python 3.14, `functools.partial` objects implement the method descriptor protocol. A partial stored directly on a class can therefore bind an instance differently than in Python 3.13. Use `staticmethod(partial(...))` when the intended behavior is a non-binding callable. Class-level definitions should be reviewed.

### Garbage collection and interpreter modes

The incremental cyclic-GC change introduced in Python 3.14.0 was reverted in 3.14.5. CPython 3.14.11 therefore avoids that temporary early-3.14 behavior. This migration deliberately uses the ordinary GIL-enabled interpreter with the experimental JIT disabled; free-threaded and JIT modes are separate compatibility and performance projects, not assumed safe for LtMAO's native extensions.

### audioop

The standard-library `audioop` module was removed in Python 3.13, not Python 3.14. The existing application already uses the `audioop-lts` compatibility package. This branch pins a CPython 3.14-compatible release and tests the PCM `mul` operation used by BNK playback.

### Native extension ABI

A CPython-version-specific `.pyd` must match the interpreter ABI. This branch rebuilds or installs CPython 3.14-compatible versions of PySide6, Pillow, PyAudio/PortAudio, pywin32, pyzstd, xxhash, charset-normalizer, and Autodesk FBX.

The PySide6 version is raised to 6.10.3 because the 6.8.2.1 build in `nxt` does not declare Python 3.14 support. PortAudio is built for Windows MME, DirectSound, WASAPI, and WDM-KS; PyAudio is compiled against that PortAudio library. The Autodesk FBX 2020.3.4 Python binding is rebuilt for CPython 3.14.

## Blender and Maya host runtimes

Blender runs its own bundled Python. Lemon3D's generated Blender startup script adds `src` and only the FBX adapter matching the Blender host ABI. It does not expose the CPython 3.14 package directory to Python 3.11/3.13 hosts. A Blender build that actually uses CPython 3.14 may use `cpy/Lib/site-packages`. Keep the ABI-specific adapters outside `cpy`:

- Blender 5.0 / CPython 3.11: `res/tools/lemon3d/fbx_bindings/blender-5.0/fbx.cp311-win_amd64.pyd`
- Blender 5.1+ / CPython 3.13: `res/tools/lemon3d/fbx_bindings/blender-5.1/fbx.cp313-win_amd64.pyd`
- LtMAO's own embedded CPython 3.14: `cpy/Lib/site-packages/fbx.cp314-win_amd64.pyd`

The bundled `cpy` directory is therefore strictly CPython 3.14; it must not contain Python 3.11 or 3.13 extension binaries. The workflow tests each Blender host binding with its corresponding interpreter and the new CPython 3.14 binding with the embedded runtime. The Blender 5.0/5.1 host checks use only the external adapter directory and `src`, without adding `cpy/Lib/site-packages` to their import path.

Maya's plug-in resolves its additional dependencies from the separate `epython/Lib/site-packages` directory and imports Maya's own `maya.*` modules. This migration replaces `cpy`, not Maya's host interpreter or external `epython` environment. Maya plug-in sources are syntax-compiled, but they must be exercised inside their supported Autodesk Maya installations to validate the host integration.

## Verification gates

The Windows workflow:

1. Builds a clean CPython 3.14.11 embeddable runtime and installs pinned dependencies.
2. Builds PortAudio, PyAudio, and the Autodesk FBX binding for CPython 3.14.
3. Rejects all non-3.14 ABI binaries from `cpy`. Blender's CPython 3.11 and 3.13 FBX adapters are kept separately under `res/tools/lemon3d/fbx_bindings`.
4. Verifies the Python DLLs and MSVC runtime files exist and that `python314.dll` exports `Py_Main`, which the native `LtMAO.exe` launcher resolves.
5. Compiles the application with `SyntaxWarning` treated as an error; audits removed standard-library imports and annotation introspection; imports application modules; and exercises CLI, Pillow, audioop-lts, Zstandard, WAD pack/unpack, xxhash, PortAudio, Win32 COM, Qt, SVG rendering, and FBX round-trips.
6. Checks both external Blender FBX ABI adapters under their corresponding Python versions, including a manager initialization and Lemon3D import.
7. Builds and compares every GUI page against the current `nxt` baseline. The cross-version comparison allows at most 0.8% changed pixels per page because the baseline uses PySide6 6.8.2.1 while the candidate uses PySide6 6.10.3; the separate comparison after normalizing both sides to identical PySide6 6.10.3 requires exact pixel equality (0.0% changed pixels).
8. Measures first-window visibility using thirty-one alternating samples per interpreter, and separately reports interpreter bootstrap versus application startup. It also records five repeated per-stage profiles with prewarming enabled and five with the concurrent prewarm worker disabled as a diagnostic only; production retains prewarming so the first page is already built for the first visible frame. Online hash downloads are omitted to keep the comparison deterministic. Small millisecond differences from one CI run are not a target-machine guarantee.
9. Builds the native launcher and starts it with Qt's offscreen platform, checking for startup-error logs and confirming that the GUI event loop stays alive.

The startup benchmark uses the embedded `cpy/python.exe` path to compare the complete application startup sequence under the two runtimes. It is a migration-bundle comparison, not a claim that the CPython interpreter alone is faster or slower.

### Current CI performance observation (30 December 2026)

The latest 31-pair alternating Windows CI run used identical application source and identical PySide6 6.10.3 files on both interpreters. Its median first-window time was 280.927 ms on Python 3.13 and 296.545 ms on Python 3.14 (+15.618 ms / +5.56%). Median absolute deviation was 3.605 ms and 7.029 ms respectively. The measured application portion was +15.174 ms; the paired GUI interpreter-bootstrap portion was +0.498 ms. A separate minimal `python.exe -c pass` comparison was +1.477 ms. Five-sample stage profiles attributed about +9.346 ms to `LtMAO.qtGUI` import with prewarming enabled, while QApplication creation and initial page construction were effectively unchanged. A no-prewarm profile showed a similar +6.427 ms Qt import difference and a +3.217 ms initial-page difference.

An earlier 31-pair run on the same runner measured a smaller +10.601 ms / +3.83% median difference. The variation between those two CI runs means the exact slowdown is not stable enough to project onto user hardware, but both indicate that Python 3.14's Qt/application import path deserves attention. The combined import-time traces show additional 3.14 standard-library work, including `annotationlib`, `dataclasses`, `_colorize`, `traceback`, and `compression.zstd`/ `zipfile`. Since the trace runs while the first-page prewarm worker is also importing modules, its per-module attribution is not fully thread-isolated; it does not prove that any one of these modules causes the full GUI-stage difference. The separate stage profiles do show a repeatable `qtGUI` import-stage gap, but we have not justified patching Shiboken or replacing Python's standard-library modules to chase it. These are Windows GitHub-runner measurements, not measurements on the target PC; the benchmark remains available for an on-device comparison.

The offscreen Qt font catalogue on the CI runner reports zero installed font families for both interpreters. The tofu glyphs in headless screenshots are therefore a runner limitation, not a cross-version text-rendering difference; GUI screenshots are used to validate layout and widget construction only.

Startup scheduling follows the first-window priority: the GUI is shown without waiting for hash synchronization, then the hash worker is queued on the first event-loop turn after the window-show callback. The old pre-show 50 ms wait and first-report handshake have been removed. The hash helper uses a small event-backed future for download coordination, and the updater imports `ThreadPoolExecutor` only when update work is requested. This avoids unnecessary startup imports while keeping hash sync asynchronous after the first window.

## Before merging into nxt

- Change the temporary updater branch setting in `src/LtMAO/updater.py` from `migration/python-3.14` back to `nxt`.
- Confirm the Python 3.14 runtime bundle has been published on this branch.
- Confirm the published `LtMAO.exe` has passed native launcher validation and is linked to the same `cpy/python314.dll` blob present in the final runtime bundle; rebuild it if that DLL changes before merging.
- Review the full GUI pixel-diff artifact and the repeated startup timing report.
- Keep Blender's CPython 3.11/3.13 FBX adapters under `res/tools/lemon3d/fbx_bindings`, outside the embedded `cpy` runtime; keep Maya's external interpreter separate.
- Do not merge while any CI validation gate is failing or skipped.
