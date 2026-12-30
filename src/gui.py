import os
import sys
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def relaunch_with_bundled_runtime():
    """Ensure the GUI is hosted by LtMAO.exe, with a portable-Python fallback."""
    if os.name != 'nt':
        return False

    launcher = os.path.normcase(os.path.abspath(
        os.path.join(ROOT_DIR, 'LtMAO.exe')
    ))

    # Existing shortcuts may still target pythonw.exe directly. Detect the
    # actual Windows process image (not sys.executable): the embedded launcher
    # intentionally sets Python's argv[0] to cpy\\pythonw.exe, while the real
    # process image remains LtMAO.exe.
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    get_module_file_name = kernel32.GetModuleFileNameW
    get_module_file_name.argtypes = (
        wintypes.HMODULE,
        wintypes.LPWSTR,
        wintypes.DWORD,
    )
    get_module_file_name.restype = wintypes.DWORD
    process_image = ctypes.create_unicode_buffer(32768)
    length = get_module_file_name(
        None, process_image, len(process_image)
    )
    current_image = (
        os.path.normcase(os.path.abspath(process_image.value))
        if length and length < len(process_image)
        else ''
    )

    # Hand off old Python-targeted shortcuts to the native host. A launch
    # started by LtMAO.exe itself is already in the correct process and must
    # not spawn a second GUI.
    if os.path.isfile(launcher) and current_image != launcher:
        import subprocess
        subprocess.Popen([launcher], cwd=ROOT_DIR, close_fds=True)
        return True

    bundled_python = os.path.normcase(os.path.abspath(
        os.path.join(ROOT_DIR, 'cpy', 'python.exe')
    ))
    bundled_pythonw = os.path.normcase(os.path.abspath(
        os.path.join(ROOT_DIR, 'cpy', 'pythonw.exe')
    ))
    current_python = os.path.normcase(os.path.abspath(sys.executable))

    # Keep the real-path fallback for users who start LtMAO through a symlink
    # or alternate path when the native launcher is not present.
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


class EarlyLog:
    """Keep what is printed before the window's log panel exists, then pass it on."""

    def __init__(self):
        import threading
        self.lock = threading.Lock()
        self.texts = []
        self.target = None

    def write(self, text):
        with self.lock:
            if self.target is None:
                self.texts.append(text)
            else:
                self.target.write(text)

    def flush(self):
        pass

    def replay(self, target):
        if target is self:    # the log panel was never connected
            return
        with self.lock:
            self.target = target
            for text in self.texts:
                target.write(text)
            self.texts.clear()


def report_completed_update():
    """Return a verified update notice; keep it until its popup is dismissed."""
    notice_file = os.path.join(ROOT_DIR, 'pref', 'update_notice.json')
    if not os.path.isfile(notice_file):
        return None

    import json

    try:
        with open(notice_file, 'r', encoding='utf-8') as marker:
            data = json.load(marker)
    except (OSError, ValueError, TypeError):
        data = None

    version = data.get('version') if isinstance(data, dict) else ''
    description = data.get('description', '') if isinstance(data, dict) else ''
    if not isinstance(version, str) or not version:
        version = ''
    if not isinstance(description, str):
        description = ''

    try:
        with open(os.path.join(ROOT_DIR, 'version'), 'r', encoding='utf-8') as source:
            installed_version = source.read().strip()
    except OSError:
        installed_version = ''

    if version and version == installed_version:
        return version, description, notice_file

    # A stale or malformed marker must not produce a false update notification.
    try:
        os.remove(notice_file)
    except OSError:
        pass
    return None


def start_hash_sync():
    """Start CDTB hash downloads in the background. Returns an event that is
    set once the sync has printed its first line."""
    import threading
    import traceback

    first_report = threading.Event()

    def sync_hashes():
        try:
            from LtMAO import hash_helper
            hash_helper.on_first_report = first_report.set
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
        finally:
            first_report.set()

    worker = threading.Thread(
        target=sync_hashes,
        name='sync_ctdb_hashes',
        daemon=True,
    )
    worker.start()
    return first_report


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
        from LtMAO import setting
        setting.init()  # cheap (JSON); the theme and window geometry need it

        # Hash synchronization runs in the background and starts now, so that
        # connecting to the server overlaps building the window instead of
        # waiting for it. Its messages are shown once the log panel exists.
        early_log = EarlyLog()
        sys.stdout = early_log
        first_report = start_hash_sync()

        # Import the first page's modules while Qt and the window are built.
        from LtMAO import launch_prewarm
        launch_prewarm.start(setting.get('qtGUI.page_id', 1))

        from LtMAO import qtGUI

        # Start hash synchronization on the first event-loop turn after the
        # main window has been shown. Starting its Python import before Qt has
        # painted the first frame competes with GUI construction for the GIL.
        original_after_window_shown = qtGUI.after_window_shown

        def after_window_shown():
            qtGUI.QTimer.singleShot(0, start_hash_sync)
            original_after_window_shown()

        qtGUI.after_window_shown = after_window_shown

        def on_shown():
            # The log panel is connected now; replay queued startup output
            # without waiting for the hash worker before the first frame.
            notice = report_completed_update()
            if notice:
                version, description, notice_file = notice

                def clear_notice():
                    try:
                        os.remove(notice_file)
                    except OSError:
                        pass

                qtGUI.show_update_notice(
                    version,
                    description,
                    on_closed=clear_notice,
                )
            early_log.replay(sys.stdout)

        qtGUI.show(on_shown=on_shown)
    except SystemExit:
        raise
    except Exception as error:
        report_startup_error(error)
        raise
