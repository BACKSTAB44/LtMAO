import os
import sys


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_winlt_admin_action(action):
    import ctypes
    import traceback

    from LtMAO import setting, winLT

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
            message = 'LtMAO Explorer context menus were installed successfully.'
            title = 'LtMAO — Explorer contexts installed'
            icon = 0x40
        elif action == 'remove':
            winLT.Context.remove_contexts()
            message = 'LtMAO Explorer context menus were removed successfully.'
            title = 'LtMAO — Explorer contexts removed'
            icon = 0x40
        else:
            raise ValueError(f'Unknown Explorer context action: {action}')

    except Exception as error:
        details = traceback.format_exc()
        message = f'Could not update Explorer context menus.\n\n{error}\n\n{details[-1800:]}'
        title = 'LtMAO — Explorer context error'
        icon = 0x10

    ctypes.windll.user32.MessageBoxW(None, message, title, icon)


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
            run_winlt_admin_action('set')
            raise SystemExit(0)
        if len(sys.argv) > 1 and sys.argv[1] == '--winlt-remove':
            run_winlt_admin_action('remove')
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
