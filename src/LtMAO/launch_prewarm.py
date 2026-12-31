"""Import the modules of the page LtMAO will open first, in the background.

gui.py calls start() as early as possible. The imports (audio libraries, file
parsers, Windows APIs...) then overlap the slow Qt and main-window setup instead
of running afterwards, one after another, while the first page is being built.
This module must stay tiny and import nothing heavy itself.
"""
import threading
from importlib import import_module

# Modules each tool page imports when it is built, by page id.
PAGE_MODULES = {
    1: ('hash_helper', 'pyRitoFile'),
    2: ('hash_helper', 'mask_viewer', 'pyRitoFile'),
    3: ('hapiBin',),
    14: ('hash_helper', 'hacksaw'),
    5: ('bumpath',),
    6: ('hash_helper', 'pyRitoFile', 'wad_tool'),
    7: ('sborf',),
    9: ('texsmart', 'mipmap_stripper'),
    10: ('bnk_tool',),
    11: ('wiwawe',),
    12: ('troygrade',),
    13: ('winLT', 'tex_thumbnail_provider'),
    15: ('mandown',),
}

_thread = None


def modules_for(page_id):
    return PAGE_MODULES.get(page_id, ())


def _import_all(names):
    for name in names:
        try:
            import_module(f'{__package__}.{name}')
        except Exception as error:   # the page reports its own import errors
            print(f'launch_prewarm: skipped {name}: {error}')


def start(page_id):
    """Begin importing the modules of `page_id` on a worker thread."""
    global _thread
    names = modules_for(page_id)
    if not names or _thread is not None:
        return
    _thread = threading.Thread(
        target=_import_all, args=(names,), name='ltmao-launch-prewarm', daemon=True
    )
    _thread.start()


def wait(timeout=3.0):
    """Block until the early imports finished (or `timeout` seconds passed)."""
    if _thread is not None:
        _thread.join(timeout)
