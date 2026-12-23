import os
import traceback

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT_DIR)

try:
    from LtMAO import winLT

    winLT.Shortcut.create_shortcut(
        os.path.join(ROOT_DIR, 'LtMAO.lnk'),
        os.path.join(ROOT_DIR, 'res', 'themes', 'raora', 'appicon.ico'),
    )
except Exception:
    log_file = os.path.join(ROOT_DIR, 'pref', 'shortcut_error.log')
    try:
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        with open(log_file, 'w', encoding='utf-8') as output:
            output.write(traceback.format_exc())
    except OSError:
        pass
