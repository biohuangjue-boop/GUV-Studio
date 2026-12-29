"""Bounded, measured-only support for a temporary loss of edge contrast."""

import math

from guvstudio.selection.clear_rules import evaluate as clarity


def _positive(v):
    return type(v) in (float, int) and math.isfinite(v) and v > 0


def _weak(o, level):
    q = o[24] if len(o) > 24 else None
    if not isinstance(q, dict):
        return False
    codes = clarity(q, level)["reasons"]
    if not codes or q.get("contact") or not all(c in ("weak_edge", "open_arc") for c in codes):
        return False
    limits = (0.75, 0.125, 0.15) if level == "strict" else (0.65, 0.20, 0.22)
    for key, low, high in zip(
        ("edgeCoverage", "gapFraction", "radialSpread"), (limits[0], 0, 0), (1, *limits[1:]), strict=True
    ):
        x = q.get(key)
        if type(x) not in (float, int) or not low <= x <= high:
            return False
    m = o[27] if len(o) > 27 else None
    return (
        isinstance(m, list)
        and len(m) >= 6
        and all(_positive(x) for x in m[3:6])
        and 1 <= m[3] <= 1.15
        and 0.88 <= m[4] <= 1.01
        and 0.97 <= m[5] <= 1.001
    )


def _consistent(chain, scale):
    points = []
    for _, _, o in chain:
        if not (all(_positive(o[k]) for k in (19, 20, 23)) and str(o[22]).startswith("原图")):
            return False
        x, y, d = o[1] * scale, o[2] * scale, o[20]
        if points:
            a, b, c = points[-1]
            small = min(d, c)
            if max(d, c) > 1.16 * small or math.hypot(x - a, y - b) > 0.24 * small:
                return False
        points.append((x, y, d))
    for i, (x, y, d) in enumerate(points[1:-1], 1):
        w = i / (len(points) - 1)
        a, b, c = (p + w * (q - p) for p, q in zip(points[0], points[-1], strict=True))
        if abs(d - c) > 0.15 * c or math.hypot(x - a, y - b) > 0.18 * c:
            return False
    return True


def support(field, ids, reasons, level, check):
    """Use only original anchors. Never fill a missing row, rewrite an ID or modify raw clarity."""
    scale = field.get("pixelScale") or (1 if field.get("spatialUnit") == "px" else None)
    if not _positive(scale):
        return
    active = {}
    previous = None
    for j, (fr, numbers, codes) in enumerate(zip(field["frames"], ids, reasons, strict=True)):
        check()
        if previous != fr["sourceFrame"] - 1:
            active = {}
        previous = fr["sourceFrame"]
        following = {}
        for i, (n, o, code) in enumerate(zip(numbers, fr["objects"], codes, strict=True)):
            chain = active.get(n)
            if code in ("stable", "short_segment"):
                if chain and len(chain) > 1 and _consistent([*chain, (j, i, o)], scale):
                    a, b, _ = chain[0]
                    reasons[a][b] = codes[i] = "stable"
                    for t, k, _ in chain[1:]:
                        reasons[t][k] = "track_support"
                following[n] = [(j, i, o)]
            elif chain and len(chain) < 4 and code == "shape" and _weak(o, level):
                following[n] = [*chain, (j, i, o)]
        active = following
