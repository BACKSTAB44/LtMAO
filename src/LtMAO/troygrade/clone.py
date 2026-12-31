"""Fast deep copy for the plain dict/list/str/number data Troygrade works on."""

from marshal import dumps, loads


def clone(value):
    # Same result as copy.deepcopy (shared references stay shared), but the
    # copying happens in C. deepcopy was a fifth of the conversion time.
    return loads(dumps(value))
