import os, os.path, json

class SETTINGS:
    __settings__ = {}
    local_dir = './pref'
    local_file = f'{local_dir}/settings.json'
    __needs_save__ = False

def get(key, default):
    if key in SETTINGS.__settings__:
        return SETTINGS.__settings__[key]
    return default

def set(key, value):
    SETTINGS.__settings__[key] = value

def load():
    with open(SETTINGS.local_file, 'r', encoding='utf-8') as f:
        SETTINGS.__settings__ = json.load(f)

def save():
    # Create the settings directory only when settings actually need to be
    # persisted. A fresh launch can use in-memory defaults without writing
    # an empty settings file before the first window is displayed.
    os.makedirs(SETTINGS.local_dir, exist_ok=True)
    with open(SETTINGS.local_file, 'w+', encoding='utf-8') as f:
        json.dump(SETTINGS.__settings__, f, indent=4, ensure_ascii=False)
    SETTINGS.__needs_save__ = False

def save_if_needed():
    if SETTINGS.__needs_save__:
        save()

def init():
    # Existing preferences are loaded as before. On a fresh installation,
    # keep defaults in memory and defer creating pref/settings.json until the
    # first real setting change or window-state save.
    SETTINGS.__needs_save__ = False
    try:
        load()
    except FileNotFoundError:
        SETTINGS.__settings__ = {}

    settings = SETTINGS.__settings__
    changed = False

    # Migrate the old [x, y, width, height] geometry into the current
    # [left, top, right, bottom] window-state format. The newer window state
    # wins when both formats are present.
    if 'qtGUI.geometry' in settings:
        legacy_geometry = settings.pop('qtGUI.geometry')
        changed = True
        try:
            x, y, width, height = (int(value) for value in legacy_geometry)
            valid_legacy_geometry = width > 0 and height > 0
        except (TypeError, ValueError):
            valid_legacy_geometry = False

        state = settings.get('qtGUI.window')
        try:
            left, top, right, bottom = (
                int(value) for value in state['rect']
            )
            valid_state = right > left and bottom > top
        except (KeyError, TypeError, ValueError):
            valid_state = False

        if not valid_state and valid_legacy_geometry:
            settings['qtGUI.window'] = {
                'rect': [x, y, x + width, y + height],
                'maximized': False,
            }

    # Troygrade folder selections are session-only and should not survive
    # closing LtMAO.
    for key in ('troygrade.input_folder', 'troygrade.output_folder'):
        if key in settings:
            del settings[key]
            changed = True

    SETTINGS.__needs_save__ = changed
