import os, os.path, json

class SETTINGS:
    __settings__ = {}
    local_dir = './pref'
    local_file = f'{local_dir}/settings.json'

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

def init():
    # Existing preferences are loaded as before. On a fresh installation,
    # keep defaults in memory and defer creating pref/settings.json until the
    # first real setting change or window-state save.
    try:
        load()
    except FileNotFoundError:
        SETTINGS.__settings__ = {}
