"""Matplotlib shares fonts, rcParams and pyplot figures across desktop projects."""

from functools import wraps
from threading import RLock

_PLOTS = RLock()


def serialize_plots(fn):
    @wraps(fn)
    def draw(*args, **kwargs):
        with _PLOTS:
            return fn(*args, **kwargs)

    return draw
