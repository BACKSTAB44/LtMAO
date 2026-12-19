import os
import sys
from time import perf_counter


STARTUP_STARTED = perf_counter()
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_winlt_admin_action(action, status_file=None):
    import ctypes
    import traceback

    from LtMAO import setting, winLT

    succeeded = False
    if status_file:
        status_file = os.path.abspath(status_file)

    try:
        os.chdir(ROOT_DIR)
        setting.init()

        if action == 'set':
            for shell_id, commands in winLT.Context.submenus.items():
                for command_id in commands:
                    commands[command_id] = setting.get(
                        f'winLT.{shell_id}.{command_id}', True
                    )
            icon_file = os.path.join(
                ROOT_DIR, 'res', 'themes', 'raora', 'appicon.ico'
            )
            winLT.Context.create_contexts(icon_file)
            message = 'winLT: Finish: Set Explorer Contexts (administrator)'
        elif action == 'remove':
            winLT.Context.remove_contexts()
            message = 'winLT: Finish: Remove Explorer Contexts (administrator)'
        else:
            raise ValueError(f'Unknown Explorer context action: {action}')
        succeeded = True

    except Exception as error:
        details = traceback.format_exc()
        message = (
            f'winLT: Error: Could not update Explorer context menus: {error}\n'
            f'{details[-1800:]}'
        )

    if status_file:
        try:
            status_directory = os.path.dirname(status_file)
            if status_directory:
                os.makedirs(status_directory, exist_ok=True)
            temporary_file = status_file + '.tmp'
            with open(temporary_file, 'w', encoding='utf-8') as output:
                output.write(message)
            os.replace(temporary_file, status_file)
            return
        except Exception as error:
            message = f'{message}\nCould not report the result to LtMAO: {error}'
            succeeded = False

    # Success is reported in LtMAO's log, not in a modal Windows dialog.
    if succeeded:
        try:
            print(message)
        except Exception:
            pass
        return

    # Keep a visible error fallback for direct/manual elevated invocations.
    ctypes.windll.user32.MessageBoxW(
        None, message, 'LtMAO — Explorer context error', 0x10
    )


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

    from LtMAO import setting, hash_helper

    # Resolve user-configured hash paths before the worker starts.
    setting.init()
    hash_helper.init()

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

        if len(sys.argv) > 1 and sys.argv[1] == '--winlt-set':
            status_file = sys.argv[2] if len(sys.argv) > 2 else None
            run_winlt_admin_action('set', status_file)
            raise SystemExit(0)
        if len(sys.argv) > 1 and sys.argv[1] == '--winlt-remove':
            status_file = sys.argv[2] if len(sys.argv) > 2 else None
            run_winlt_admin_action('remove', status_file)
            raise SystemExit(0)

        # Begin downloading hash tables before importing PySide6 and building
        # the GUI. The worker runs concurrently with the remaining startup.
        start_hash_sync()

        from LtMAO import qtGUI
        qtGUI.qtwidgets.startup_started = STARTUP_STARTED
        qtGUI.show()
    except SystemExit:
        raise
    except Exception as error:
        report_startup_error(error)
        raise
