from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--disable-prewarm", action="store_true")
    args = parser.parse_args()

    process_start = int(
        os.environ.get("LTMAO_GUI_TEST_START_NS") or time.perf_counter_ns()
    )
    script_entry = time.perf_counter_ns()
    root = args.root.resolve()
    output = args.output.resolve()
    os.chdir(root)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYTHONUTF8", "1")

    profile: dict[str, float] = {}

    def mark(name: str, started: int) -> None:
        profile[name] = round((time.perf_counter_ns() - started) / 1_000_000, 3)

    started = time.perf_counter_ns()
    from LtMAO import setting
    setting.init()
    mark("setting_import_and_init", started)

    startup_page_id = 1
    setting.set("qtGUI.page_id", startup_page_id)
    hash_fixture_root = os.path.abspath(
        os.environ.get("LTMAO_TEST_HASH_ROOT")
        or os.path.join(os.environ.get("TEMP", str(root.parent)), "ltmao-gui-hash-fixture")
    )
    for key, folder in (
        ("CDTBHashes.local_dir", "cdtb_hashes"),
        ("ExtractedHashes.local_dir", "extracted_hashes"),
        ("CustomHashes.local_dir", "custom_hashes"),
    ):
        setting.set(key, os.path.join(hash_fixture_root, folder))

    started = time.perf_counter_ns()
    from LtMAO import launch_prewarm
    original_import_all = launch_prewarm._import_all

    def traced_import_all(names):
        worker_started = time.perf_counter_ns()
        try:
            return original_import_all(names)
        finally:
            mark("launch_prewarm_worker_import", worker_started)

    launch_prewarm._import_all = traced_import_all
    original_prewarm_wait = launch_prewarm.wait

    def traced_prewarm_wait(*positional, **keywords):
        wait_started = time.perf_counter_ns()
        try:
            return original_prewarm_wait(*positional, **keywords)
        finally:
            mark("launch_prewarm_wait", wait_started)

    launch_prewarm.wait = traced_prewarm_wait
    if args.disable_prewarm:
        launch_prewarm.start = lambda page_id: None
    else:
        launch_prewarm.start(startup_page_id)
    mark("launch_prewarm_import_and_start", started)

    started = time.perf_counter_ns()
    import LtMAO.qtGUI as qtGUI
    from LtMAO.qtGUI import window_frame
    mark("qtGUI_import", started)
    window_frame.IS_WINDOWS = False

    def wrap_function(name: str) -> None:
        original = getattr(qtGUI, name, None)
        if not callable(original):
            return

        def wrapped(*positional, **keywords):
            started_at = time.perf_counter_ns()
            try:
                return original(*positional, **keywords)
            finally:
                mark(name, started_at)

        setattr(qtGUI, name, wrapped)

    for name in (
        "setup_application_style",
        "prepare_theme",
        "before_main_window",
        "build_main_window",
        "after_main_window",
        "build_initial_page",
        "write_startup_lines",
    ):
        wrap_function(name)

    real_application = qtGUI.QApplication

    def create_application(*positional, **keywords):
        started_at = time.perf_counter_ns()
        try:
            return real_application(*positional, **keywords)
        finally:
            mark("QApplication_create", started_at)

    qtGUI.QApplication = create_application

    real_show_restored = window_frame.StandardWindow.show_restored

    def show_restored(window, *positional, **keywords):
        started_at = time.perf_counter_ns()
        try:
            return real_show_restored(window, *positional, **keywords)
        finally:
            mark("window_show_restored", started_at)

    window_frame.StandardWindow.show_restored = show_restored

    original_after_window_shown = qtGUI.after_window_shown

    def start_hash_worker() -> None:
        def initialize_hash_paths() -> None:
            try:
                from LtMAO import hash_helper
                hash_helper.init()
            except Exception:
                import traceback
                traceback.print_exc()

        started_at = time.perf_counter_ns()
        threading.Thread(
            target=initialize_hash_paths,
            name="ltmao-profile-hash-init",
            daemon=True,
        ).start()
        mark("hash_worker_start_after_show", started_at)

    def after_window_shown() -> None:
        profile["first_window_visible_total"] = round(
            (time.perf_counter_ns() - process_start) / 1_000_000, 3
        )
        qtGUI.QTimer.singleShot(0, start_hash_worker)
        original_after_window_shown()
        qtGUI.QTimer.singleShot(0, qtGUI.qtwidgets.app.quit)

    qtGUI.after_window_shown = after_window_shown

    started = time.perf_counter_ns()
    qtGUI.show()
    mark("qtGUI_show_event_loop_total", started)

    output.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "python": sys.version.split()[0],
        "profile_ms": profile,
        "interpreter_bootstrap_ms": round((script_entry - process_start) / 1_000_000, 3),
        "application_startup_ms": round(
            profile.get("first_window_visible_total", 0.0)
            - (script_entry - process_start) / 1_000_000,
            3,
        ),
        "prewarm_enabled": not args.disable_prewarm,
        "window_visible": "first_window_visible_total" in profile,
    }
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["window_visible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
