from __future__ import annotations

import os
import sys
import threading
import time


# PowerShell sets this from its own Stopwatch immediately before process launch.
# On Windows, both Stopwatch and perf_counter use QueryPerformanceCounter.
PROCESS_START_NS = int(
    os.environ.get("LTMAO_GUI_TEST_START_NS") or time.perf_counter_ns()
)
SCRIPT_ENTRY_NS = time.perf_counter_ns()


def main() -> int:
    # Parse the fixed test arguments without importing argparse into the timed
    # startup path.
    argv = sys.argv[1:]

    def argument_value(name: str) -> str:
        try:
            return argv[argv.index(name) + 1]
        except (ValueError, IndexError):
            raise SystemExit(f"Missing required argument: {name}")

    startup_only = "--startup-only" in argv
    root = os.path.abspath(argument_value("--root"))
    output = os.path.abspath(argument_value("--output"))
    os.makedirs(output, exist_ok=True)
    os.chdir(root)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYTHONUTF8", "1")

    # Mirror gui.py's local startup preparation: load settings, initialize
    # hash paths on a worker (without network sync), and prewarm the saved
    # first page before importing/building the Qt window.
    from LtMAO import setting
    setting.init()

    # The full-page capture pass leaves the disposable baseline settings on
    # its last page (102). Pin both interpreters to the same first page before
    # prewarming and before Qt reads the saved page selection; otherwise the
    # startup samples measure different page builders.
    startup_page_id = 1
    setting.set("qtGUI.page_id", startup_page_id)

    # The baseline checkout and candidate checkout live in different folders.
    # Force identical temporary hash paths so the hash-helper page compares
    # widgets rather than different absolute checkout paths.
    hash_fixture_root = os.path.abspath(
        os.environ.get("LTMAO_TEST_HASH_ROOT")
        or os.path.join(os.environ.get("TEMP", os.path.dirname(root)), "ltmao-gui-hash-fixture")
    )
    for key, folder in (
        ("CDTBHashes.local_dir", "cdtb_hashes"),
        ("ExtractedHashes.local_dir", "extracted_hashes"),
        ("CustomHashes.local_dir", "custom_hashes"),
    ):
        setting.set(key, os.path.join(hash_fixture_root, folder))

    from LtMAO import launch_prewarm
    launch_prewarm.start(startup_page_id)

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

        from PySide6.QtCore import QEventLoop
        import json

        for item in list(control.all):
            page_id = item.page_id
            page_name = item.name.replace("\n", " ").strip() or str(page_id)
            record = {"id": page_id, "name": page_name, "built": False, "screenshot": None}
            try:
                control.on_page_id_changed(True, page_id)
                app.processEvents()
                settle_loop = QEventLoop()
                qtGUI.QTimer.singleShot(100, settle_loop.quit)
                settle_loop.exec()
                app.processEvents()
                if not item.built:
                    raise RuntimeError("Page builder returned without marking the page built.")
                screenshot = window.grab()
                if screenshot.isNull():
                    raise RuntimeError("Qt returned a null main-window screenshot.")
                filename = f"page_{page_id}.png"
                destination = os.path.join(output, filename)
                if not screenshot.save(destination, "PNG"):
                    raise RuntimeError("Could not save page screenshot.")
                record["built"] = True
                record["screenshot"] = filename
                record["size"] = [screenshot.width(), screenshot.height()]

                # Capture key geometry for pages whose Qt 6.10 widget sizing
                # differs slightly from the Qt 6.8 baseline. These values let
                # us distinguish real layout changes from 1px paint-edge noise.
                if page_id in (1, 3, 5, 7, 10, 14, 102):
                    def geometry_of(target):
                        geometry = target.geometry()
                        minimum = target.minimumSize()
                        hint = target.sizeHint()
                        return {
                            "class": type(target).__name__,
                            "geometry": list(geometry.getRect()),
                            "minimum_size": [minimum.width(), minimum.height()],
                            "size_hint": [hint.width(), hint.height()],
                            "visible": target.isVisible(),
                        }

                    record["content_geometry"] = geometry_of(item.content)
                    page_layout = item.content.layout()
                    if page_layout is not None:
                        record["layout"] = {
                            "margins": list(page_layout.getContentsMargins()),
                            "spacing": page_layout.spacing(),
                        }

                    hacksaw_page = getattr(item.content, "hacksaw_page", None)
                    if hacksaw_page is not None:
                        named_widgets = (
                            "mode_box", "palette_area", "strip", "count_box",
                            "hsl_area", "target_hue_area", "mode_spacer",
                            "recolor_button", "filter_area", "filter_strip",
                            "search_line", "tree", "asset_list", "preview",
                            "preview_info",
                        )
                        record["widget_geometry"] = {
                            name: geometry_of(getattr(hacksaw_page, name))
                            for name in named_widgets
                            if isinstance(getattr(hacksaw_page, name, None), type(window))
                            or hasattr(getattr(hacksaw_page, name, None), "geometry")
                        }

                print(f"OK page {page_id}: {page_name}")
            except Exception as error:
                record["error"] = f"{type(error).__name__}: {error}"
                result["failures"].append(record.copy())
                import traceback
                traceback.print_exc()
                print(f"FAIL page {page_id}: {page_name}: {error}")
            result["pages"].append(record)
            app.processEvents()

        report = os.path.join(output, "gui-pages.json")
        with open(report, "w", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
        qtGUI.QTimer.singleShot(0, app.quit)

    original_after_window_shown = qtGUI.after_window_shown

    def start_test_hash_init() -> None:
        # Match production scheduling: start local hash-path initialization
        # only after the main window has been shown. Do not perform network I/O.
        def initialize_hash_paths() -> None:
            try:
                from LtMAO import hash_helper
                hash_helper.init()
            except Exception:
                import traceback
                traceback.print_exc()

        threading.Thread(
            target=initialize_hash_paths,
            name="ltmao-test-hash-init",
            daemon=True,
        ).start()

    def after_window_shown() -> None:
        first_show_ns = time.perf_counter_ns()
        result["window_visible_ms"] = round(
            (first_show_ns - PROCESS_START_NS) / 1_000_000, 3
        )
        result["interpreter_bootstrap_ms"] = round(
            (SCRIPT_ENTRY_NS - PROCESS_START_NS) / 1_000_000, 3
        )
        result["application_startup_ms"] = round(
            (first_show_ns - SCRIPT_ENTRY_NS) / 1_000_000, 3
        )
        # Queue local hash setup for the first event-loop turn after show().
        # It cannot hold up the first visible frame or contend with its build.
        qtGUI.QTimer.singleShot(0, start_test_hash_init)
        original_after_window_shown()
        if startup_only:
            qtGUI.QTimer.singleShot(0, qtGUI.qtwidgets.app.quit)
        else:
            qtGUI.QTimer.singleShot(150, exercise_pages)

    qtGUI.after_window_shown = after_window_shown
    qtGUI.show()

    if startup_only:
        if not isinstance(result.get("window_visible_ms"), (int, float)):
            print("FAIL: GUI window did not reach its first visible state.")
            return 1
        import json
        report = os.path.join(output, "gui-pages.json")
        with open(report, "w", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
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
