from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path


# PowerShell sets this from its own Stopwatch immediately before process launch.
# On Windows, both Stopwatch and perf_counter use QueryPerformanceCounter.
PROCESS_START_NS = int(
    os.environ.get("LTMAO_GUI_TEST_START_NS") or time.perf_counter_ns()
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--startup-only",
        action="store_true",
        help="Measure the first visible window and exit without building all pages.",
    )
    args = parser.parse_args()

    root = args.root.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    os.chdir(root)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYTHONUTF8", "1")

    # Mirror gui.py's local startup preparation: load settings, initialize
    # hash paths on a worker (without network sync), and prewarm the saved
    # first page before importing/building the Qt window.
    from LtMAO import setting
    setting.init()

    hash_init_finished = threading.Event()

    def initialize_hash_paths() -> None:
        try:
            from LtMAO import hash_helper
            hash_helper.init()
        finally:
            hash_init_finished.set()

    threading.Thread(
        target=initialize_hash_paths,
        name="ltmao-test-hash-init",
        daemon=True,
    ).start()

    from LtMAO import launch_prewarm
    launch_prewarm.start(setting.get("qtGUI.page_id", 1))

    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    import LtMAO.qtGUI as qtGUI
    from LtMAO.qtGUI import window_frame

    # The app's custom Windows frame uses HWND APIs; the offscreen Qt backend
    # has no native desktop window. Keep the app's own client UI intact and
    # bypass only the OS-specific frame operations for deterministic captures.
    window_frame.IS_WINDOWS = False

    result = {"python": sys.version.split()[0], "pages": [], "failures": []}

    def exercise_pages() -> None:
        control = qtGUI.control
        app = qtGUI.qtwidgets.app
        window = qtGUI.qtwidgets.main_window
        window.resize(1280, 733)
        app.processEvents()

        for item in list(control.all):
            page_id = item.page_id
            page_name = item.name.replace("\n", " ").strip() or str(page_id)
            record = {"id": page_id, "name": page_name, "built": False, "screenshot": None}
            try:
                control.on_page_id_changed(True, page_id)
                app.processEvents()
                QTest.qWait(100)
                app.processEvents()
                if not item.built:
                    raise RuntimeError("Page builder returned without marking the page built.")
                screenshot = window.grab()
                if screenshot.isNull():
                    raise RuntimeError("Qt returned a null main-window screenshot.")
                filename = f"page_{page_id}.png"
                destination = output / filename
                if not screenshot.save(str(destination), "PNG"):
                    raise RuntimeError("Could not save page screenshot.")
                record["built"] = True
                record["screenshot"] = filename
                record["size"] = [screenshot.width(), screenshot.height()]
                print(f"OK page {page_id}: {page_name}")
            except Exception as error:
                record["error"] = f"{type(error).__name__}: {error}"
                result["failures"].append(record.copy())
                traceback.print_exc()
                print(f"FAIL page {page_id}: {page_name}: {error}")
            result["pages"].append(record)
            app.processEvents()

        report = output / "gui-pages.json"
        report.write_text(json.dumps(result, indent=2), encoding="utf-8")
        QTimer.singleShot(0, app.quit)

    def after_window_shown() -> None:
        # This callback is reached immediately after the first window is shown.
        result["window_visible_ms"] = round(
            (time.perf_counter_ns() - PROCESS_START_NS) / 1_000_000, 3
        )
        # Keep this test deterministic: no updater request, delayed prebuild,
        # or background imports are started by the production startup hook.
        if args.startup_only:
            QTimer.singleShot(0, qtGUI.qtwidgets.app.quit)
        else:
            QTimer.singleShot(150, exercise_pages)

    qtGUI.after_window_shown = after_window_shown

    def before_first_show() -> None:
        # Production gui.py waits for the first hash-sync report for at most
        # 50 ms before showing the window. The test performs local path setup
        # only, deliberately omitting external hash downloads.
        hash_init_finished.wait(0.05)

    qtGUI.show(on_shown=before_first_show)

    if args.startup_only:
        if not isinstance(result.get("window_visible_ms"), (int, float)):
            print("FAIL: GUI window did not reach its first visible state.")
            return 1
        report = output / "gui-pages.json"
        report.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(
            f"PASS: first window visible in {result['window_visible_ms']:.3f} ms "
            f"under CPython {result['python']}."
        )
        return 0

    if result["failures"]:
        print(f"FAIL: {len(result['failures'])} GUI page(s) could not be built.")
        return 1
    expected = {item["id"] for item in result["pages"]}
    if len(expected) != len(result["pages"]) or not result["pages"]:
        print("FAIL: GUI page coverage is incomplete or contains duplicate page IDs.")
        return 1
    print(f"PASS: built and captured {len(result['pages'])} GUI pages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
