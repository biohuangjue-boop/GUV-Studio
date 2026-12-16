"""Size range validation and selection shared by the desktop preview and analysis."""

from math import isfinite

BASE_DIAMETER = 3.0


def validate_range(minimum, maximum):
    minimum, maximum = float(minimum), float(maximum)
    if not all(isfinite(v) and v >= 0 for v in (minimum, maximum)):
        raise ValueError("最小、最大直径都需为大于或等于 0 的有限数字")
    if maximum and maximum < minimum:
        raise ValueError("最大直径需大于或等于最小直径，也可设为 0 表示不限")
    return minimum, maximum


def classify_diameter(diameter, minimum, maximum):
    if not isfinite(diameter) or diameter <= 0:
        raise ValueError("候选缺少有效的等效直径")
    if diameter < minimum:
        return "small"
    if maximum and diameter > maximum:
        return "large"
    return "keep"


def filter_candidates(objects, minimum, maximum):
    """Retain original candidate objects and order, including both endpoints."""
    minimum, maximum = validate_range(minimum, maximum)
    return [obj for obj in objects if classify_diameter(obj["d"], minimum, maximum) == "keep"]


def combine_pools(base, low_objects):
    """Keep the legacy 3-unit pool intact and append distinct smaller candidates."""
    from guvstudio.segmentation.multiscale import _overlaps

    combined = list(base)
    geometry = [((obj["x"], obj["y"]), obj["r"]) for obj in combined]
    for obj in low_objects:
        if not 0 < obj["d"] < BASE_DIAMETER:
            continue
        center = (obj["x"], obj["y"])
        if _overlaps(center, obj["r"], geometry):
            continue
        combined.append({**obj, "proposal_scale": "size_low"})
        geometry.append((center, obj["r"]))
    return combined
