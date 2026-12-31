"""Two-dimensional coverage of a pair of circular candidates."""

import numpy as np


def overlap_fraction(a, b, distance):
    """Intersection area as fractions of each projected disk."""
    if distance >= a + b:
        return 0.0, 0.0
    if distance <= abs(a - b):
        area = np.pi * min(a, b) ** 2
    else:
        u = np.clip((distance**2 + a * a - b * b) / (2 * distance * a), -1.0, 1.0)
        v = np.clip((distance**2 + b * b - a * a) / (2 * distance * b), -1.0, 1.0)
        area = a * a * np.arccos(u) + b * b * np.arccos(v) - distance * a * np.sqrt(max(0.0, 1.0 - u * u))
    return float(area / (np.pi * a * a)), float(area / (np.pi * b * b))
