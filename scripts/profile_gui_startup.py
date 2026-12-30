from __future__ import annotations

# Keep the profiler's pre-GUI imports as close as possible to gui.py. The
# earlier version imported argparse, pathlib and json before measuring; those
# libraries are not part of the application's normal launch path.
import os
import sys
import time


PROCESS_START_NS = int(
    os.environ.get("LTMAO_GUI_TEST_START_NS") or time.perf_counter_ns()
)
SCRIPT_ENTRY_NS = time.perf_counter_ns()


def argument_value(name: str) -> str:
    try:
        return sys.argv[sys.argv.index(name) + 1]
    except (ValueError, IndexError):
        raise SystemExit(f"Missing required argument: {name}")


def main() -> int:
    root = os.path.abspath(argument_value("--root"))
    output = os.path.abspath(argument_value("--output"))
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
    disable_prewarm = "--disable-prewarm" in sys.argv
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

    started = time.perf_counter_ns()
    from LtMAO import launch_prewarm
    if not disable_prewarm:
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
        # Match gui.py: import threading only after the first window is shown.
        import threading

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
            (time.perf_counter_ns() - PROCESS_START_NS) / 1_000_000, 3
        )
        qtGUI.QTimer.singleShot(0, start_hash_worker)
        original_after_window_shown()
        qtGUI.QTimer.singleShot(0, qtGUI.qtwidgets.app.quit)

    qtGUI.after_window_shown = after_window_shown

    started = time.perf_counter_ns()
    qtGUI.show()
    mark("qtGUI_show_event_loop_total", started)

    # Output serialization is intentionally after first show and after the
    # measured event loop, so json/pathlib imports do not affect startup.
    import json

    os.makedirs(os.path.dirname(output), exist_ok=True)
    interpreter_bootstrap_ms = round(
        (SCRIPT_ENTRY_NS - PROCESS_START_NS) / 1_000_000, 3
    )
    report = {
        "python": sys.version.split()[0],
        "profile_ms": profile,
        "interpreter_bootstrap_ms": interpreter_bootstrap_ms,
        "application_startup_ms": round(
            profile.get("first_window_visible_total", 0.0)
            - interpreter_bootstrap_ms,
            3,
        ),
        "window_visible": "first_window_visible_total" in profile,
        "prewarm_enabled": not disable_prewarm,
    }
    with open(output, "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    print(json.dumps(report, indent=2))
    return 0 if report["window_visible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
