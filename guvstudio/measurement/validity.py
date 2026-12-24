"""Use the same quantitative eligibility for summaries, exports and agent reads."""

import math

_NO_RADIUS_COLUMN = object()


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _usable(raw, pixels, clipped, status):
    # A rounded fraction can be zero despite a saturated pixel. Check the status too.
    return (
        status == "实测"
        and _finite(raw)
        and _finite(pixels)
        and pixels > 0
        and _finite(clipped)
        and clipped == 0
    )


def core_valid(values, radius=_NO_RADIUS_COLUMN):
    """A missing radius fails when saved in the source. Long-format channel rows lack this column."""
    return (
        isinstance(values, (list, tuple))
        and len(values) >= 8
        and _usable(values[0], values[6], values[5], values[7])
        and (radius is _NO_RADIUS_COLUMN or (_finite(radius) and radius > 0))
    )


def core_clipped(values):
    return values[7] == "达到编码上限" or (_finite(values[5]) and values[5] > 0)


def region_valid(values, offset):
    return (
        isinstance(values, (list, tuple))
        and len(values) >= offset + 5
        and _usable(values[offset], values[offset + 2], values[offset + 3], values[offset + 4])
    )
