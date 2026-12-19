import os
import sys
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def relaunch_with_bundled_runtime():
    """Restart under the portable interpreter when launched by system Python."""
    if os.name != 'nt':
        return False

    bundled_python = os.path.normcase(os.path.realpath(
        os.path.join(ROOT_DIR, 'cpy', 'python.exe')
    ))
    bundled_pythonw = os.path.normcase(os.path.realpath(
        os.path.join(ROOT_DIR, 'cpy', 'pythonw.exe')
    ))
    current_python = os.path.normcase(os.path.realpath(sys.executable))

    if current_python in (bundled_python, bundled_pythonw):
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
    """Start CDTB hash downloads before importing the Qt GUI."""
    import threading
    import traceback

    from LtMAO import setting

    # Settings are a small local JSON file and must be available before
    # constructing the window. Hash helper and parser imports run in the worker.
    setting.init()

    def sync_hashes():
        try:
            from LtMAO import hash_helper

            # The GUI and this worker start concurrently. Once this import
            # returns, hash_helper is fully initialized and its public flush
            # function is guaranteed to exist. If the GUI logger is not ready
            # yet, the buffered messages remain queued for log.link_main_window.
            hash_helper.flush_startup_log()
            hash_helper.init()
            hash_helper.CDTBHashes.sync_all()
            hash_helper.flush_startup_log()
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
        f'LtMAO could not start: {error}\n\n'
        f'Full details were saved to:\n{log_file}'
    )
    try:
        ctypes.windll.user32.MessageBoxW(
            None, message, 'LtMAO startup error', 0x10
        )
    except Exception:
        pass


if __name__ == '__main__':
    os.chdir(ROOT_DIR)

    try:
        if relaunch_with_bundled_runtime():
            raise SystemExit(0)

        # Begin downloading hash tables before importing PySide6 and building
        # the GUI. The worker runs concurrently with the remaining startup.
        start_hash_sync()

        from LtMAO import qtGUI
        qtGUI.show()
    except SystemExit:
        raise
    except Exception as error:
        report_startup_error(error)
        raise
