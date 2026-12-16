"""Verify near-stationary vesicle positions directly on each locating plane."""

from bisect import bisect_left
from collections import defaultdict

import cv2
import numpy as np

from guvstudio.segmentation.edge_circle import measure_edge

SOURCE = "原图局部补找（全段位置）"
VERSION = 1


def _sites(originals, indices, isolated, drift, check):
    """Group directly detected nearby positions in drift-corrected coordinates."""
    positions = []
    radii = []
    groups = []
    bins = defaultdict(list)
    cell = 12.0
    for t, (rows, index, eligible) in enumerate(zip(originals, indices, isolated, strict=True)):
        check()
        for i in np.flatnonzero(eligible):
            xy = index.xy[i] - drift[t]
            r = index.r[i]
            j, _ = rows[i]
            reach = max(1.2, 0.29 * r)
            low = np.floor((xy - reach) / cell).astype(int)
            high = np.floor((xy + reach) / cell).astype(int)
            candidates = []
            for x in range(low[0], high[0] + 1):
                for y in range(low[1], high[1] + 1):
                    for k in bins.get((x, y), ()):
                        if groups[k][-1][0] == t:
                            continue
                        if not 0.72 <= r / radii[k] <= 1.39:
                            continue
                        distance = float(np.hypot(*(xy - positions[k])))
                        if distance <= max(1.2, 0.29 * min(r, radii[k])):
                            candidates.append((distance, k))
            if candidates:
                groups[min(candidates)[1]].append((t, j, xy, r))
            else:
                k = len(groups)
                bins[tuple(np.floor(xy / cell).astype(int))].append(k)
                groups.append([(t, j, xy, r)])
                positions.append(xy)
                radii.append(r)
    return groups


def _measure(raw, scale, unit, expected, r):
    xy = (expected + 0.5) * scale - 0.5
    r *= scale
    # Fit the actual edge on this frame. Search a wider radius range only
    # when nearby native radii have a closed edge off the original guess.
    for factor in (1.0, 0.86, 1.16):
        fit = measure_edge(raw, *xy, r * factor, 1.09)
        if fit is None:
            continue
        point, poly, support, _ = fit
        area = float(cv2.contourArea(poly))
        radius = float(np.sqrt(area / np.pi))
        if support < 0.84 or not 0.72 <= radius / r <= 1.32:
            continue
        if np.linalg.norm(point - xy) > max(1.5, 0.29 * r):
            continue
        rr = np.linalg.norm(poly - point, axis=1)
        if float(np.std(rr)) > 0.085 * radius:
            continue
        x, y = (point + 0.5) / scale - 0.5
        return dict(
            x=float(x),
            y=float(y),
            r=radius / scale,
            d=2 * radius * unit,
            area=area * unit**2,
            poly=((poly + 0.5) / scale - 0.5).astype("float32"),
            quality=100 * support,
            source=SOURCE,
            recovery_evidence=dict(positionSearch=True, edgeSupport=support),
        )
    return None


def _measure_plane(source, scene, locator, time, scale, unit, requests):
    if not requests:
        return []
    from guvstudio.imaging import sources as source_io

    raw = source_io.source_data(source).plane(scene, source.z, time, locator)
    found = []
    for site, xy, r, anchors in requests:
        obj = _measure(raw, scale, unit, xy, r)
        if obj is None:
            continue
        obj["recovery_evidence"].update(
            anchorFrame=anchors[0][0], anchorCandidate=anchors[0][1], nearbyAnchors=anchors[1:]
        )
        found.append((site, obj))
    return found


def add_candidates(frames, plan, originals, indices, isolated, drift, check, progress, pool, workers):
    """Search predicted empty positions in both time directions before identity assignment."""
    from guvstudio.core.geometry import SIDE
    from guvstudio.core.runtime import frame_concurrency, ordered_frames
    from guvstudio.imaging.sources import spatial_scale
    from guvstudio.tracking.open_recovery import _Index

    times = plan["times"]
    source = plan["source"]
    scale = plan["size"] / SIDE
    sites = _sites(originals, indices, isolated, drift, check)
    seen = [[ref[0] for ref in group] for group in sites]
    audited = dict(version=VERSION, positions=len(sites), considered=0, added=0)
    direct = {i: set(seq) for i, seq in enumerate(seen)}

    def work():
        for t, frame in enumerate(frames):
            check()
            if frame.get("reg") is None:
                continue
            occupied = _Index(frame["objects"])
            guesses = []
            for site, group in enumerate(sites):
                jt = bisect_left(seen[site], t)
                if jt < len(group) and group[jt][0] == t:
                    continue
                near = sorted(group[max(0, jt - 1) : jt + 1], key=lambda row: abs(times[row[0]] - times[t]))
                _, _, xy, r = near[0]
                anchors = [(times[q] + 1, j + 1) for q, j, _, _ in near]
                guesses.append((site, xy + drift[t], r, anchors))
            if guesses:
                xy = np.array([row[1] for row in guesses])
                r = np.array([row[2] for row in guesses])
                blocked = occupied.occupied_many(xy, r)
                requests = [g for g, b in zip(guesses, blocked, strict=True) if not b]
            else:
                requests = []
            audited["considered"] += len(requests)
            yield (
                t,
                (source, plan["scene"], plan["locator"], times[t], scale, spatial_scale(source), requests),
            )

    hits = [[] for _ in frames]
    supported = defaultdict(set)
    limit = frame_concurrency(plan, workers)
    for t, rows in ordered_frames(pool, limit, _measure_plane, work(), check):
        hits[t] = rows
        for site, _ in rows:
            supported[site].add(t)
        if progress:
            progress(times[t] + 1)
    for t, rows in enumerate(hits):
        check()
        candidates = []
        for site, o in rows:
            # Isolated responses are weak evidence for a vesicle lingering
            # at a previously observed location. Require a neighboring rim
            # measurement or a nearby directly detected observation.
            around = range(max(0, t - 2), min(len(times), t + 3))
            if any(
                q != t and abs(times[q] - times[t]) <= 2 and (q in direct[site] or q in supported[site])
                for q in around
            ):
                candidates.append(o)
        other = _Index(frames[t]["objects"])
        neighbor = _Index(candidates)
        for i, o in enumerate(candidates):
            xy = neighbor.xy[i]
            if other.occupied(xy, o["r"]) or neighbor.occupied(xy, o["r"], skip=i):
                continue
            frames[t]["objects"].append(o)
            audited["added"] += 1
    return audited
