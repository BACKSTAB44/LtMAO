"""Lazy exports for LtMAO's file-format readers.

Importing the package itself must stay cheap: the GUI and startup hash sync
only need the package namespace. Individual parsers load on first use.
"""
from importlib import import_module

__all__ = (
    'structs',
    'stream',
    'helper',
    'skl',
    'skn',
    'anm',
    'blnd',
    'so',
    'mapgeo',
    'bin',
    'bnk',
    'wpk',
    'tex',
    'wad',
    'manifest',
)


def __getattr__(name):
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    module = import_module(f'.{name}', __name__)
    globals()[name] = module
    return module


def __dir__():
    return sorted(set(globals()) | set(__all__))
