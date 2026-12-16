"""Remeasure short detector gaps near an isolated, independently detected vesicle."""

from functools import lru_cache

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.tracking.scale_tracking import _match, _observed_edge, _panel, _profile_edge, _xy

SOURCE = "原图局部补找"
MAX_GAP = 3


def measure_missing(anchor_image, current_image, obj, expected, scale, unit, membrane):
    """Return a fresh native-edge measurement. Expected center is in native pixels."""
    old = (_xy(obj) + 0.5) * scale - 0.5
    radius = obj["r"] * scale
    if radius < 4.5:
        return None
    expected = np.asarray(expected, dtype=float)
    step = max(1.0, radius / 16.0)
    # Sparse fluorescence has independent shot noise in each exposure. Smooth
    # the matching patches before resampling, while measuring edges on raw data.
    sigma = min(2.0, max(0.7, 0.05 * radius)) if membrane else 0.0
    panel = _panel(anchor_image, old, radius, step, sigma)
    current = _panel(current_image, expected, radius, step, sigma)
    if panel is None or current is None:
        return None
    reach = max(3, int(np.ceil(0.4 * radius / step)))
    best = None
    for factor in (1.0, 0.92, 1.08):
        match = _match(panel, current, radius / step, factor, reach)
        if match is not None and (best is None or match[1] > best[0]):
            best = match[1], expected + (match[0] - current[1]) * step, factor
        if best and best[0] >= 0.94:
            break
    if best is None or best[0] < 0.82:
        return None
    forward, xy, factor = best
    edge = _observed_edge(anchor_image, old, radius)
    if edge is None:
        edge = _profile_edge(anchor_image, obj, scale, unit, membrane, "auto")
    if edge is None:
        return None
    origin, base_r, _, sign, _ = edge
    xy = xy + factor * (origin - old)
    if isinstance(sign, str):
        x, y = (xy + 0.5) / scale - 0.5
        edge = _profile_edge(
            current_image, dict(x=x, y=y, r=base_r * factor / scale, poly=None), scale, unit, membrane, sign
        )
    else:
        edge = _observed_edge(current_image, xy, base_r * factor, sign)
    if edge is None:
        return None
    pos, r, poly, _, support = edge
    ratio = r / base_r
    if (
        not 0.82 <= ratio <= 1.20
        or np.linalg.norm(pos - xy) > max(1.7, 0.13 * r)
        or np.linalg.norm(pos - expected) > 0.44 * radius + 1
        or abs(np.log(ratio / factor)) > 0.15
    ):
        return None
    reference = _panel(anchor_image, origin, base_r, step, sigma)
    target = _panel(current_image, pos, r, step, sigma)
    if reference is None or target is None:
        return None
    reverse = _match(target, reference, r / step, 1.0 / ratio, reach)
    if (
        reverse is None
        or reverse[1] < 0.82
        or np.linalg.norm(reverse[0] - reference[1]) * step > max(1.7, 0.12 * base_r)
    ):
        return None
    x, y = (pos + 0.5) / scale - 0.5
    return dict(
        x=float(x),
        y=float(y),
        r=float(r / scale),
        d=float(2 * r * unit),
        area=float(cv2.contourArea(poly) * unit**2),
        poly=((poly + 0.5) / scale - 0.5).astype("float32"),
        quality=float(100 * min(forward, reverse[1])),
        source=SOURCE,
        recovery_evidence=dict(
            forwardSimilarity=float(np.clip(forward, 0, 1)),
            reverseSimilarity=float(np.clip(reverse[1], 0, 1)),
            edgeSupport=float(support),
        ),
    )


class _Index:
    def __init__(self, objects):
        self.xy = np.array([_xy(o) for o in objects]).reshape(-1, 2)
        self.r = np.array([o["r"] for o in objects])
        self.tree = cKDTree(self.xy)
        self.maximum = self.r.max(initial=0.0)

    def occupied_many(self, points, radii, *, same_objects=False):
        # Run the same strict core-intersection test in bounded batches.
        found = np.zeros(len(points), dtype=bool)
        for first in range(0, len(points), 128):
            chunk = points[first : first + 128]
            groups = self.tree.query_ball_point(
                chunk, 0.85 * (radii[first : first + len(chunk)] + self.maximum) + 1
            )
            lengths = np.fromiter(map(len, groups), dtype=np.intp, count=len(chunk))
            if not lengths.any():
                continue
            row = np.repeat(np.arange(first, first + len(chunk)), lengths)
            col = np.concatenate([np.asarray(group, dtype=np.intp) for group in groups if group])
            near = np.linalg.norm(points[row] - self.xy[col], axis=1) < 0.85 * (radii[row] + self.r[col]) + 1
            if same_objects:
                near &= row != col
            found[row[near]] = True
        return found

    def occupied(self, point, r, skip=None):
        # Reject intersecting cores and superimposed candidates at different scales.
        for i in self.tree.query_ball_point(point, 0.85 * (r + self.maximum) + 1):
            if i != skip and np.linalg.norm(point - self.xy[i]) < 0.85 * (r + self.r[i]) + 1:
                return True
        return False


def _recover_plane(source, scene, locator, scale, unit, current, requests):
    from guvstudio.imaging import sources as source_io

    if not requests:
        return []

    @lru_cache(maxsize=MAX_GAP + 1)
    def raw(time):
        return source_io.source_data(source).plane(scene, source.z, time, locator)

    return _recover_requests(raw, source, scale, unit, current, requests)


def _recover_requests(raw, source, scale, unit, current, requests):
    found_rows = []
    for ref, j, obj, xy, expected in requests:
        found = measure_missing(
            raw(ref),
            raw(current),
            obj,
            (expected + 0.5) * scale - 0.5,
            scale,
            unit,
            source.membrane is not None,
        )
        if found is not None:
            ax, ay = (xy + 0.5) * scale - 0.5
            found["recovery_evidence"].update(
                anchorFrame=ref + 1, anchorCandidate=j + 1, anchorX=float(ax), anchorY=float(ay)
            )
            found_rows.append(found)
    return found_rows


def add_candidates(frames, plan, cancel, progress=None, *, pool=None, workers=1, position_progress=None):
    from guvstudio.core.geometry import SIDE
    from guvstudio.imaging import sources as source_io
    from guvstudio.imaging.sources import spatial_scale
    from guvstudio.tracking.open_tracking import _distinct

    source = plan["source"]
    scale = plan["size"] / SIDE
    unit = spatial_scale(source)
    times = plan["times"]
    audit = dict(version=1, considered=0, added=0, maxGap=MAX_GAP)
    plan["localRecovery"] = audit
    if len(frames) < 2:
        return
    # Freeze the global observations. A local recovery can never seed another search.
    originals = [[(j, fr["objects"][j]) for j in _distinct(fr["objects"])[0]] for fr in frames]
    indices = [_Index([o for _, o in row]) for row in originals]
    isolated = [
        (idx.r * scale >= 4.5) & ~idx.occupied_many(idx.xy, idx.r, same_objects=True) for idx in indices
    ]
    drift = np.zeros((len(frames), 2))
    for t in range(1, len(frames)):
        cancel()
        a, b = (fr.get("reg") for fr in frames[t - 1 : t + 1])
        drift[t] = drift[t - 1]
        if a is not None and b is not None:
            a, b = (np.float32(im) for im in (a, b))
            shift, score = cv2.phaseCorrelate(
                a - cv2.GaussianBlur(a, (0, 0), 6), b - cv2.GaussianBlur(b, (0, 0), 6)
            )
            if score > 0.25 and np.linalg.norm(shift) < 14:
                drift[t] += 2 * np.array(shift)

    @lru_cache(maxsize=MAX_GAP + 1)
    def raw(t):
        return source_io.source_data(source).plane(plan["scene"], source.z, t, plan["locator"])

    from guvstudio.core.runtime import frame_concurrency, ordered_frames

    def inputs():
        for t, fr in enumerate(frames):
            cancel()
            if fr.get("reg") is None:
                continue
            requests = []
            for ref in range(t - 1, max(-1, t - 1 - MAX_GAP), -1):
                if times[t] - times[ref] > MAX_GAP:
                    break
                idx = indices[ref]
                eligible = np.flatnonzero(isolated[ref])
                for q in range(t, ref, -1):
                    cancel()
                    if not eligible.size:
                        break
                    positions = idx.xy[eligible] + drift[q] - drift[ref]
                    eligible = eligible[~indices[q].occupied_many(positions, idx.r[eligible])]
                audit["considered"] += len(eligible)
                for i in eligible:
                    j, obj = originals[ref][i]
                    center = idx.xy[i]
                    requests.append((times[ref], j, obj, center, center + drift[t] - drift[ref]))
            yield t, (source, plan["scene"], plan["locator"], scale, unit, times[t], requests)

    def serial(src, scene, locator, scale, unit, current, requests):
        return _recover_requests(raw, src, scale, unit, current, requests)

    limit = frame_concurrency(plan, workers) if pool is not None else 1
    worker = _recover_plane if pool is not None and limit > 1 else serial
    for t, found_rows in ordered_frames(pool, limit, worker, inputs(), cancel):
        fr = frames[t]
        proposals = [found for found in found_rows if not indices[t].occupied(_xy(found), found["r"])]
        final_index = _Index(proposals)
        for i, found in enumerate(proposals):
            if final_index.occupied(final_index.xy[i], found["r"], skip=i):
                continue
            fr["objects"].append(found)
            audit["added"] += 1
        if progress:
            progress(times[t] + 1)
    if position_progress is not None:
        from guvstudio.tracking.position_search import add_candidates as search_positions

        result = search_positions(
            frames, plan, originals, indices, isolated, drift, cancel, position_progress, pool, workers
        )
        audit["positionSearch"] = result
        audit["added"] += result["added"]


def _exclude_background(exterior, found, scale):
    if exterior is None:
        return
    # Background samples are spaced four native pixels apart. Apply the same
    # six-detector-pixel exclusion margin as the original detector.
    poly = ((found["poly"] + 0.5) * scale - 0.5) / 4.0
    lo = np.maximum(0, np.floor(poly.min(axis=0) - 2 * scale - 2).astype(int))
    hi = np.minimum(exterior.shape[::-1], np.ceil(poly.max(axis=0) + 2 * scale + 3).astype(int))
    x, y = lo
    mask = np.zeros((hi[1] - y, hi[0] - x), "uint8")
    cv2.fillPoly(mask, [np.rint(poly - lo).astype("int32")], 1)
    pad = max(1, int(np.ceil(1.5 * scale)))
    mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * pad + 1, 2 * pad + 1)))
    exterior[y : hi[1], x : hi[0]][mask != 0] = False


def attach_observations(local_rows, tracks, plan, channel, cancel, *, primary_frames=None):
    """Keep confident identities tied to a measured global anchor in each fit."""
    from guvstudio.core.geometry import SIDE, native_center
    from guvstudio.tracking.open_tracking import Identity

    times = plan["times"]
    owners = {(times[t] + 1, o["_review_index"] + 1): tr for tr in tracks for t, o in tr.hits.items()}
    events = plan["open_events"]
    counter = max((tr.number for tr in tracks), default=0) + 1
    for t, rows in enumerate(local_rows):
        cancel()
        counts = plan["open_frame_counts"][t]
        counts["localRecovered"] = 0
        claims = []
        for j, o in rows:
            evidence = o["recovery_evidence"]
            owner = owners.get((evidence["anchorFrame"], evidence["anchorCandidate"]))
            if (
                evidence.get("method") == "outline_gap"
                and owners.get(tuple(evidence["endObservation"])) is not owner
            ):
                owner = None
            if evidence.get("positionSearch") and any(
                other is not None and other is not owner
                for other in (owners.get(tuple(a)) for a in evidence["nearbyAnchors"])
            ):
                owner = None
            claims.append(owner)
        if primary_frames is not None and rows:
            pool = primary_frames[t]["objects"]
            del pool[rows[0][0] :]
        original_claims = [
            owner
            for (_, o), owner in zip(rows, claims, strict=True)
            if not o["recovery_evidence"].get("positionSearch")
        ]
        for (j, o), owner in zip(rows, claims, strict=True):
            is_position = o["recovery_evidence"].get("positionSearch")
            competing = claims if is_position else original_claims
            unique = (
                owner is not None
                and not owner.tentative
                and t not in owner.hits
                and sum(x is owner for x in competing) == 1
            )
            possible = []
            if "trackingStartFrame" in plan and (not unique or t == 0):
                if primary_frames is not None:
                    plan["localRecovery"]["added"] -= 1
                    plan["localRecovery"]["identityWithheld"] = (
                        plan["localRecovery"].get("identityWithheld", 0) + 1
                    )
                continue
            if primary_frames is not None:
                if not unique:
                    plan["localRecovery"]["added"] -= 1
                    plan["localRecovery"]["identityWithheld"] = (
                        plan["localRecovery"].get("identityWithheld", 0) + 1
                    )
                    continue
                j = len(pool)
                o["_review_index"] = j
                pool.append(o)
                _exclude_background(primary_frames[t].get("exterior"), o, plan["size"] / SIDE)
            if unique:
                tr = owner
                status = "local_recovery"
            else:
                # Every fit keeps the same physically measured rows. Identity
                # conflicts are recorded as provisional and fail the stability gate.
                possible = sorted(
                    owner.possible if owner and owner.tentative else [owner.number] if owner else []
                )
                tr = Identity(counter, tentative=True)
                counter += 1
                tracks.append(tr)
                counts["provisional"] += 1
                status = "ambiguous"
            hit = dict(o, source=channel + " · " + o.get("source", SOURCE), open_status=status)
            if possible:
                hit["open_possible_numbers"] = possible
            tr.hits[t] = hit
            tr.last = max(tr.last, t)
            counts["localRecovered"] += 1
            if is_position:
                counts["positionRecovered"] = counts.get("positionRecovered", 0) + 1
            counts["observed"] += 1
            counts["candidates"] += 1
            x, y = native_center(o, plan["size"])
            events.append(
                dict(
                    t=t,
                    sourceFrame=times[t] + 1,
                    number=tr.number,
                    event=status,
                    candidate=j + 1,
                    x=float(x),
                    y=float(y),
                    diameter=float(o["d"]),
                    possibleNumbers=possible,
                    gap=0,
                    recoveryEvidence=dict(o["recovery_evidence"]),
                )
            )
    by_id = {tr.number: tr for tr in tracks}
    for e in events:
        if e["event"] == "reappear":
            t = e["t"]
            tr = by_id.get(e["number"])
            if tr is not None:
                earlier = [q for q in range(t - 1, max(-1, t - e["gap"] - 1), -1) if q in tr.hits]
                if earlier:
                    e["gap"] = abs(times[t] - times[earlier[0]]) - 1
                    if not e["gap"]:
                        e["event"] = "local_continuity"
                        tr.hits[t] = dict(
                            tr.hits[t], open_status="linked", source=channel + "逐帧实测 · 原图补找后连续观测"
                        )
                        plan["open_frame_counts"][t]["reappeared"] -= 1
    events.sort(key=lambda e: (e["t"], e["candidate"]))
