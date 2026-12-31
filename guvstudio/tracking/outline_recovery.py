"""Optional native, non-circular re-detection between two global observations.

A time neighbour specifies a crop, never a measured outline or an intensity.
The association pass independently requires both endpoints to own the same ID.
"""

import math

import numpy as np
from scipy.spatial import cKDTree

VERSION = 1


def _geometry(objects, scale):
    a = np.array([[o["x"], o["y"], o["r"]] for o in objects], dtype=float).reshape(-1, 3)
    a[:, :2] = (a[:, :2] + 0.5) * scale - 0.5
    a[:, 2] *= scale
    return a, cKDTree(a[:, :2])


def _compatible(a, b):
    radius = min(a[2], b[2])
    return (
        radius >= 12
        and max(a[2], b[2]) <= 1.27 * radius
        and math.hypot(a[0] - b[0], a[1] - b[1]) <= 0.32 * radius
    )


def _occupied(center, coords):
    """Exclude an already detected centre or significant competing interiors."""
    if not len(coords):
        return False
    dx = coords[:, 0] - center[0]
    dy = coords[:, 1] - center[1]
    threshold = np.maximum(0.46 * center[2], 0.73 * (center[2] + coords[:, 2]))
    return bool(np.any(dx * dx + dy * dy < threshold**2))


def sites(geometries, times, t):
    """Only one or two missing adjacent images. Never chain recoveries."""
    current = geometries[t][0]
    found = []
    for left, right in ((t - 1, t + 1), (t - 1, t + 2), (t - 2, t + 1)):
        if left < 0 or right >= len(times) or times[right] - times[left] != right - left:
            continue
        earlier, first_index = geometries[left]
        later, last_index = geometries[right]
        nearby = last_index.query_ball_point(earlier[:, :2], 0.32 * earlier[:, 2])
        for i, ids in enumerate(nearby):
            a = earlier[i]
            if len(ids) != 1 or not _compatible(a, later[ids[0]]):
                continue
            j = ids[0]
            b = later[j]
            if len(first_index.query_ball_point(b[:2], 0.32 * b[2])) != 1:
                continue
            xy = a + (b - a) * ((t - left) / (right - left))
            if _occupied(xy, current):
                continue
            if right > left + 2:
                other = left + 1 if t == right - 1 else right - 1
                if _occupied(xy, geometries[other][0]):
                    continue
            found.append((xy, a, b, ((times[left] + 1, i + 1), (times[right] + 1, j + 1))))
    return found


def local_detection(raw, site, scale, unit, sensitivity, policy, cancel):
    from guvstudio.segmentation.free_outline import detect

    expected, a, b, anchors = site
    x, y, r = expected
    pad = max(40, round(2.1 * r))
    lo = np.maximum(0, np.rint([x, y]).astype(int) - pad)
    hi = np.minimum(raw.shape[::-1], np.rint([x, y]).astype(int) + pad)
    tile = raw[lo[1] : hi[1], lo[0] : hi[0]]
    if min(tile.shape) < 24 or min(*(expected[:2] - lo), *(hi - expected[:2])) < r + 4:
        return None
    threshold = {"quality": 0.90, "balanced": 0.86, "quantity": 0.83}[policy]
    tried = set()
    for factor in (1.0, 0.8, 1.2):
        level = round(min(1.5, max(0.65, sensitivity * factor)), 5)
        if level in tried:
            continue
        tried.add(level)
        cancel()
        # Only a target of similar scale can fill this gap. Exclude fine
        # texture from this local pass, but check all full-frame detections.
        rows, _ = detect(
            tile,
            max(tile.shape),
            unit,
            level,
            policy,
            cancel,
            minimum_diameter=0.7 * r * unit,
            include_regions=False,
        )
        matches = []
        for o in rows:
            c = (o["x"] + lo[0], o["y"] + lo[1], o["r"])
            if (
                math.hypot(c[0] - x, c[1] - y) > 0.19 * r
                or not _compatible(a, c)
                or not _compatible(b, c)
                or o["freeOutlineSupport"] < threshold
            ):
                continue
            matches.append((o, c))
        if len(matches) > 1:
            return None
        if matches:
            o, c = matches[0]
            poly = np.float32((o["poly"] + lo + 0.5) / scale - 0.5)
            return dict(
                o,
                x=(c[0] + 0.5) / scale - 0.5,
                y=(c[1] + 0.5) / scale - 0.5,
                r=c[2] / scale,
                poly=poly,
                source="原图局部补找 · 双侧轮廓核对",
                recovery_evidence=dict(
                    method="outline_gap",
                    anchorFrame=anchors[0][0],
                    anchorCandidate=anchors[0][1],
                    endObservation=anchors[1],
                    sensitivity=level,
                    edgeSupport=float(o["freeOutlineSupport"]),
                ),
            )
    return None


def _batch(source, scene, time, locator, scale, unit, sensitivity, policy, queries, current):
    from guvstudio.imaging import sources as source_io

    raw = source_io.source_data(source).plane(scene, source.z, time, locator)
    proposed = []
    for q in queries:
        o = local_detection(raw, q, scale, unit, sensitivity, policy, lambda: None)
        if o is None:
            continue
        center = np.array([(o["x"] + 0.5) * scale - 0.5, (o["y"] + 0.5) * scale - 0.5, o["r"] * scale])
        if not _occupied(center, current):
            proposed.append((o, center))
    # No order-dependent tie break between competing recoveries.
    return [
        o
        for i, (o, c) in enumerate(proposed)
        if not _occupied(c, np.asarray([p for j, (_, p) in enumerate(proposed) if j != i]))
    ]


def recover(frames, plan, options, pool, workers, check, progress):
    from guvstudio.core.geometry import SIDE
    from guvstudio.core.runtime import frame_concurrency, ordered_frames
    from guvstudio.imaging.sources import spatial_scale

    src = plan["source"]
    times = plan["times"]
    scale = plan["size"] / SIDE
    geometries = [_geometry(fr["objects"], scale) for fr in frames]
    audit = dict(version=1, maxGap=2, added=0, considered=0, outlineSearch=VERSION)
    plan["localRecovery"] = audit

    def jobs():
        for t in range(1, len(times) - 1):
            check()
            if plan["availability"][t].get(plan["locator"]) is not None:
                continue
            queries = sites(geometries, times, t)
            if queries:
                audit["considered"] += len(queries)
                yield (
                    t,
                    (
                        src,
                        plan["scene"],
                        times[t],
                        plan["locator"],
                        scale,
                        spatial_scale(src),
                        options.sensitivity,
                        options.detection_policy,
                        queries,
                        geometries[t][0],
                    ),
                )

    for t, rows in ordered_frames(pool, frame_concurrency(plan, workers), _batch, jobs(), check):
        check()
        frames[t]["objects"].extend(rows)
        audit["added"] += len(rows)
        progress(times[t] + 1)
