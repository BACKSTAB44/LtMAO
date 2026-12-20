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


def prepare_hash_sync():
    """Resolve hash paths. Runs once the splash is on screen (imports pyRitoFile)."""
    from LtMAO import setting, hash_helper

    # setting.init() is cheap and idempotent; qtGUI already needs it earlier.
    setting.init()
    hash_helper.init()


def warm_requests_in_background():
    """Import requests (~0.5 s on Windows) in a thread, overlapping Qt startup,
    so the hash sync can reach the network as soon as the window is visible."""
    import threading

    def warm():
        try:
            import requests  # noqa: F401
        except Exception:
            pass

    threading.Thread(target=warm, name='warm_requests', daemon=True).start()


def start_hash_sync():
    """Start CDTB hash downloads in the background (after the window is shown)."""
    import threading
    import traceback

    from LtMAO import hash_helper

    def sync_hashes():
        try:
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

        # Show the splash first. Hash-path setup (imports pyRitoFile, ~100 ms)
        # runs right after the splash is painted, and the network sync starts
        # only after the main window is visible so it never competes with
        # imports or widget construction for the GIL.
        from LtMAO import setting
        setting.init()  # cheap (JSON); the theme and window geometry need it

        warm_requests_in_background()

        from LtMAO import qtGUI
        qtGUI.show(on_splash=prepare_hash_sync, on_shown=start_hash_sync)
    except SystemExit:
        raise
    except Exception as error:
        report_startup_error(error)
        raise
