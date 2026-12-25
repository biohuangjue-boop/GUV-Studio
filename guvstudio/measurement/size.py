"""One size definition for selection, ranking, review and official exports.

Observation lengths and areas are already in field spatial units. Never
derive the selection diameter from rounded area, display vertices or o[23].
"""

from math import isfinite
from numbers import Real

SIZE_SELECTION = "per_frame_equivalent_diameter"


def valid_size(diameter, area):
    if (
        isinstance(diameter, Real)
        and isinstance(area, Real)
        and not isinstance(diameter, bool)
        and not isinstance(area, bool)
        and isfinite(diameter)
        and isfinite(area)
        and diameter > 0
        and area > 0
    ):
        return diameter, area
    return None, None


def final_size(obj, circle=False):
    """Return the exact stored diameter and area, or two missing values.

    Early records without independent contour columns have only one
    measurement. A missing value in a modern column is never backfilled.
    """
    if obj is None or len(obj) <= 14:
        return None, None
    if circle or len(obj) <= 20:
        if isinstance(obj[14], str) and obj[14].startswith("原图"):
            return valid_size(obj[4], obj[11])
        return None, None
    return valid_size(obj[20], obj[19])


def in_range(diameter, low, high):
    """Closed bounds. A zero or unset side is open. Missing size can still yield fluorescence."""
    return (not low and not high) or (
        diameter is not None and (not low or diameter >= low) and (not high or diameter <= high)
    )
