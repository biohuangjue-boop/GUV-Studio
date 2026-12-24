"""Planar measurements on the measured polygon. Never infer shape from a radius."""

import math

import cv2
import numpy as np

NAMES = ("实测轮廓周长", "外接矩形长边", "外接矩形短边", "长宽比", "圆度", "凸实度")
KEYS = ("perimeter", "box_long", "box_short", "aspect_ratio", "circularity", "solidity")


def measure(outline, area):
    """Use the exact same calibrated polygon area as the independent size measurement."""
    if outline is None or not area or area <= 0 or not math.isfinite(area):
        return None
    p = np.asarray(outline, dtype=np.float32)
    if p.size < 6 or p.size % 2 or not np.isfinite(p).all():
        return None
    p = p.reshape(-1, 2)
    a = cv2.contourArea(p)
    if a <= 0:
        return None
    scale = math.sqrt(area / a)
    length = cv2.arcLength(p, True)
    short, long = sorted(cv2.minAreaRect(p)[1])
    hull = cv2.contourArea(cv2.convexHull(p))
    if short <= 0 or length <= 0 or hull <= 0 or a > hull * 1.00001:
        return None
    return [
        round(v, 6)
        for v in (
            length * scale,
            long * scale,
            short * scale,
            long / short,
            min(1.0, 4 * math.pi * a / (length * length)),
            min(1.0, a / hull),
        )
    ]


def values(obj):
    if len(obj) > 27 and isinstance(obj[27], list) and len(obj[27]) == 6:
        return obj[27]
    if len(obj) < 23 or not obj[22] or not str(obj[22]).startswith("原图"):
        return None
    outline = obj[21] if obj[21] is not None else obj[10]
    return measure(outline, obj[19])


def attach(obj):
    if len(obj) < 27:
        obj.extend([None] * (27 - len(obj)))
    if len(obj) == 27:
        obj.append(values(obj))
