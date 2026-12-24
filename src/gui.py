import os
import sys
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def relaunch_with_bundled_runtime():
    """Restart under the portable interpreter when launched by system Python."""
    if os.name != 'nt':
        return False

    bundled_python = os.path.normcase(os.path.abspath(
        os.path.join(ROOT_DIR, 'cpy', 'python.exe')
    ))
    bundled_pythonw = os.path.normcase(os.path.abspath(
        os.path.join(ROOT_DIR, 'cpy', 'pythonw.exe')
    ))
    current_python = os.path.normcase(os.path.abspath(sys.executable))

    # The normal shortcut already uses this exact interpreter. Avoid resolving
    # filesystem aliases on every launch; keep the real-path fallback for
    # users who start LtMAO through a symlink or alternate path.
    if current_python in (bundled_python, bundled_pythonw):
        return False

    bundled_python_real = os.path.normcase(os.path.realpath(bundled_python))
    bundled_pythonw_real = os.path.normcase(os.path.realpath(bundled_pythonw))
    current_python_real = os.path.normcase(os.path.realpath(sys.executable))
    if current_python_real in (bundled_python_real, bundled_pythonw_real):
        return False

    if not os.path.isfile(bundled_pythonw):
        raise FileNotFoundError(f'Bundled Python was not found: {bundled_pythonw}')

    import subprocess
    subprocess.Popen(
        [bundled_pythonw, os.path.abspath(__file__), *sys.argv[1:]],
        cwd=ROOT_DIR,
        close_fds=True,
    )
    return True


def start_hash_sync():
    """Report a completed update, then start CDTB hash downloads in the background."""
    # The update helper writes this marker only after installing version.
    # Consume it after the GUI log is connected so the confirmation appears
    # once in the normal console/log panel, without delaying window creation.
    completion_file = os.path.join(ROOT_DIR, 'pref', 'update_completed.txt')
    try:
        with open(completion_file, 'r', encoding='utf-8') as marker:
            updated_version = marker.read().strip()
    except OSError:
        updated_version = ''

    if updated_version:
        try:
            os.remove(completion_file)
        except OSError:
            pass
        print(
            f'updater: Update completed successfully. '
            f'Updated to version {updated_version}.'
        )

    import threading
    import traceback

    def sync_hashes():
        try:
            from LtMAO import hash_helper
            hash_helper.init()
            hash_helper.CDTBHashes.sync_all()
        except Exception:
            log_file = os.path.join(ROOT_DIR, 'pref', 'hash_sync_error.log')
            try:
                os.makedirs(os.path.dirname(log_file), exist_ok=True)
                with open(log_file, 'w', encoding='utf-8') as output:
                    output.write(traceback.format_exc())
            except OSError:
                pass

    worker = threading.Thread(
        target=sync_hashes,
        name='sync_ctdb_hashes',
        daemon=True,
    )
    worker.start()


def report_startup_error(error):
    import ctypes
    import traceback

    details = traceback.format_exc()
    log_file = os.path.join(ROOT_DIR, 'pref', 'startup_error.log')
    try:
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        with open(log_file, 'w', encoding='utf-8') as output:
            output.write(details)
    except OSError:
        pass

    message = (
        f'LtMAO-nxt could not start: {error}\n\n'
        f'Full details were saved to:\n{log_file}'
    )
    try:
        ctypes.windll.user32.MessageBoxW(
            None, message, 'LtMAO-nxt startup error', 0x10
        )
    except Exception:
        pass


if __name__ == '__main__':
    try:
        # freeze_support is only needed by frozen executables. LtMAO is
        # launched as a script under its bundled Python runtime, so avoid
        # importing multiprocessing on every normal GUI startup.
        if getattr(sys, 'frozen', False):
            import multiprocessing
            multiprocessing.freeze_support()
        os.chdir(ROOT_DIR)

        if relaunch_with_bundled_runtime():
            raise SystemExit(0)

        # Load settings before the Qt window reads its geometry and page.
        # Hash-path setup and network synchronization run in the background
        # after the main window appears.
        from LtMAO import setting
        setting.init()  # cheap (JSON); the theme and window geometry need it

        # Import the first page's modules while Qt and the window are built.
        from LtMAO import launch_prewarm
        launch_prewarm.start(setting.get('qtGUI.page_id', 1))

        from LtMAO import qtGUI
        qtGUI.show(on_shown=start_hash_sync)
    except SystemExit:
        raise
    except Exception as error:
        report_startup_error(error)
        raise
