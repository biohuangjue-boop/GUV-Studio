"""Cross-frame verification against local appearance and signed membrane gradients."""

from functools import partial

import cv2
import numpy as np

from guvstudio.segmentation.edge_circle import measure_edge
from guvstudio.tracking.recovery import center, correlation_search, frame_drift, near


def profile_outline(raw, obj, scale, unit, membrane, prior=None):
    from guvstudio.segmentation.boundary import _refine

    landmark, previous = prior if prior is not None else ("auto", None)
    base = np.array([obj["x"], obj["y"]])
    current = _refine(raw, obj, scale, unit, membrane, landmark)

    def signature(item):
        if not item["edge_status"].startswith("原图"):
            return None
        vertices = item["poly"] - base
        return np.interp(
            np.arange(72) * 2 * np.pi / 72,
            np.arctan2(vertices[:, 1], vertices[:, 0]),
            np.linalg.norm(vertices, axis=1),
            period=2 * np.pi,
        )

    radial = signature(current)
    if previous is not None:

        def displacement(r):
            if r is None:
                return np.inf
            return np.percentile(abs(r - previous), 85) / max(1, np.median(previous))

        shift = displacement(radial)
        if shift > 0.13:
            angles = np.arange(72) * 2 * np.pi / 72
            poly = (base + previous[:, None] * np.column_stack((np.cos(angles), np.sin(angles)))).astype(
                "float32"
            )
            guided = _refine(
                raw, {**obj, "r": np.median(previous), "poly": poly}, scale, unit, membrane, landmark
            )
            other = signature(guided)
            if displacement(other) < shift:
                current, radial = guided, other
                shift = displacement(radial)
            if shift > 0.30:
                return {**obj, "edge_status": "局部边界位移待复核", "edge_support": None}, None
    if radial is None:
        return {**obj, "edge_status": "时序轮廓待复核", "edge_support": current["edge_support"]}, None
    landmark = "rim" if current["edge_status"] == "原图膜峰" else "disk"
    current["edge_status"] += "（时序核对）"
    return current, (landmark, radial)


def stable_outline(raw, obj, scale, unit, prior=None):
    anchor = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
    radius = obj["r"] * scale
    polarity = None
    if prior is not None:
        previous_radius, offset, polarity = prior
        # A moving search window sets the starting point. Only current image
        # gradients contribute coordinates to the exported polygon.
        radius = 0.7 * previous_radius + 0.3 * radius
        anchor += np.clip(offset, -0.12 * radius, 0.12 * radius)
    missing = {**obj, "edge_status": "时序边缘待复核", "edge_support": None}
    result = None
    if polarity is None or polarity == 0:
        inner = measure_edge(raw, *anchor, radius, polarity=1)
        outer = measure_edge(raw, *anchor, radius, polarity=-1)
        if inner is not None and outer is not None:
            mid = (inner[0] + outer[0]) / 2
            widths = np.linalg.norm(outer[1] - mid, axis=1) - np.linalg.norm(inner[1] - mid, axis=1)
            if np.mean((widths > 1) & (widths < min(14.0, 0.32 * radius))) >= 0.78:
                result = (mid, (inner[1] + outer[1]) / 2, min(inner[2], outer[2]), 0)
        if polarity == 0 and result is None:
            return missing, None
    if result is None:
        result = measure_edge(raw, *anchor, radius, polarity=polarity)
    if result is None:
        return missing, None
    xy, poly, support, sign = result
    area = cv2.contourArea(poly)
    r = np.sqrt(area / np.pi)
    if prior is not None and abs(r - previous_radius) > max(2.5, 0.18 * previous_radius):
        return missing, None
    tracked = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
    status = {0: "原图时序膜带中线", -1: "原图时序边缘（向外变暗）", 1: "原图时序边缘（向外变亮）"}[sign]
    return {
        **obj,
        "poly": ((poly + 0.5) / scale - 0.5).astype("float32"),
        "r": r / scale,
        "area": area * unit**2,
        "d": 2 * r * unit,
        "edge_support": support,
        "edge_status": status,
    }, (r, xy - tracked, sign)


def verified_recovery(frames, tracks, plan, options, cancel, max_gap=32):
    """Reacquire previously enrolled targets; leave conflicting matches unassigned."""
    from functools import lru_cache

    @lru_cache(maxsize=18)
    def image(t):
        raw = frames[t]["reg"]
        return None if raw is None else raw.astype("float32")

    @lru_cache(maxsize=1)
    def native(t):
        from guvstudio.imaging import sources as source_io
        from guvstudio.imaging.sources import tracking_channel

        source = plan["source"]
        return source_io.source_data(source).plane(
            plan["scene"], source.z, plan["times"][t], tracking_channel(source)
        )

    offsets = [np.zeros(2)]
    for t in range(1, len(frames)):
        cancel()
        a, b = image(t - 1), image(t)
        shift = frame_drift(a, b) if a is not None and b is not None else None
        offsets.append(offsets[-1] + (0 if shift is None else shift))
    # Original detections and existing matches are anchors for both passes.
    for times in (range(1, len(frames)), range(len(frames) - 2, -1, -1)):
        direction = times.step
        recent = [[] for _ in tracks]
        start = times.start - direction
        for i, hits in enumerate(tracks):
            if start in hits:
                recent[i].append(start)
        for t in times:
            cancel()
            now = image(t)
            if now is None:
                continue
            occupied = [h[t] for h in tracks if t in h]
            proposed = []
            for i, hits in enumerate(tracks):
                history = recent[i]
                if t in hits:
                    history.append(t)
                    continue
                if not history or abs(t - history[-1]) > max_gap:
                    continue
                old = history[-1]
                obj = hits[old]
                xy = center(obj)
                r = obj["r"] / 2
                if r < 2.8:
                    continue
                gap = abs(t - old)
                expected = xy + offsets[t] - offsets[old]
                reach = int(np.clip(0.60 * r + gap, 4, 16))
                match = correlation_search(image(old), now, xy, expected, r, reach)
                if match is None:
                    continue
                loc, score = match
                if score < (0.82 if gap < 3 else 0.88):
                    continue
                back = correlation_search(now, image(old), loc, xy, r, reach)
                if back is None or np.linalg.norm(back[0] - xy) > 1.3:
                    continue
                # Verify with a second template when available, limiting drift
                # away from an earlier independently detected anchor.
                earlier = next(
                    (
                        q
                        for q in reversed(history[:-1])
                        if 2 <= abs(t - q) <= max_gap + 4 and hits[q]["source"] != "双向外观与边缘寻回"
                    ),
                    None,
                )
                if earlier is not None:
                    second = correlation_search(
                        image(earlier), now, center(hits[earlier]), loc, hits[earlier]["r"] / 2, 3
                    )
                    if second is None or np.linalg.norm(second[0] - loc) > 1.6:
                        continue
                elif gap > 3 or (
                    obj["source"] == "双向外观与边缘寻回"
                    and not any(
                        abs(q - t) <= 12 and hits[q]["source"] != "双向外观与边缘寻回" for q in history
                    )
                ):
                    continue
                if gap > 5:
                    # A long gap needs another observed frame on the far side.
                    following = t + direction
                    if not 0 <= following < len(frames) or image(following) is None:
                        continue
                    expected_next = loc + offsets[following] - offsets[t]
                    confirm = correlation_search(now, image(following), loc, expected_next, r, reach)
                    if confirm is None or confirm[1] < 0.85 or score < 0.90:
                        continue
                    cycle = correlation_search(image(following), now, confirm[0], loc, r, reach)
                    if cycle is None or np.linalg.norm(cycle[0] - loc) > 1.3:
                        continue
                close = [
                    o for o in frames[t]["objects"] if np.linalg.norm(center(o) - loc) < max(2, 0.43 * r)
                ]
                if len(close) > 1:
                    continue
                if close:
                    candidate = close[0]
                    if not 0.8 < candidate["r"] / obj["r"] < 1.25:
                        continue
                else:
                    result = measure_edge(now, *loc, r)
                    if result is None:
                        ratio = plan["size"] / 488
                        raw = native(t)
                        fine = measure_edge(raw, *((loc + 0.5) * ratio - 0.5), r * ratio)
                        if fine is None:
                            continue
                        c, p, s, d = fine
                        result = ((c + 0.5) / ratio - 0.5, (p + 0.5) / ratio - 0.5, s, d)
                    fitted, poly, _, _ = result
                    if np.linalg.norm(fitted - loc) > max(1.5, 0.15 * r):
                        continue
                    poly = (2 * poly + 0.5).astype("float32")
                    area = cv2.contourArea(poly)
                    rad = np.sqrt(area / np.pi)
                    scale = (plan["source"].pixel_um or 1) * plan["size"] / 976
                    if (
                        2 * rad * scale < options.diameter
                        or poly.min() < 1
                        or np.any(
                            poly.max(axis=0)
                            >= [
                                plan["width"] * 976 / plan["size"] - 2,
                                plan["height"] * 976 / plan["size"] - 2,
                            ]
                        )
                    ):
                        continue
                    candidate = dict(
                        x=float(2 * fitted[0] + 0.5),
                        y=float(2 * fitted[1] + 0.5),
                        poly=poly,
                        r=rad,
                        area=area * scale**2,
                        d=2 * rad * scale,
                        quality=100 * score,
                    )
                if not any(near(candidate, k) for k in occupied):
                    proposed.append((i, candidate))
            for i, o in proposed:
                if any(j != i and near(o, p) for j, p in proposed):
                    continue
                tracks[i][t] = {**o, "source": "双向外观与边缘寻回"}
                recent[i].append(t)
    recover_bracketed_gaps(frames, tracks, plan, options, cancel)


def _tracking_patch(raw, xy, half):
    """Extract at integer coordinates to preserve the original pixel grid."""
    x, y = np.rint(xy).astype(int)
    if x - half < 0 or y - half < 0 or x + half >= raw.shape[1] or y + half >= raw.shape[0]:
        return None
    patch = raw[y - half : y + half + 1, x - half : x + half + 1].astype("float32")
    lo, hi = np.percentile(patch, [2, 98])
    if not hi > lo:
        return None
    patch -= float(lo)
    patch *= float(255 / (hi - lo))
    return np.clip(patch, 0, 255), np.array([x - half, y - half])


def recover_bracketed_gaps(frames, tracks, plan, options, cancel):
    """Use two fixed temporal anchors and a measured native edge for short gaps."""
    from collections import defaultdict
    from functools import lru_cache

    from guvstudio.imaging import sources as source_io
    from guvstudio.imaging.sources import spatial_scale, tracking_channel

    source = plan["source"]
    scale = plan["size"] / 976
    unit = spatial_scale(source)
    times = plan["times"]

    @lru_cache(maxsize=2)
    def plane(t):
        return source_io.source_data(source).plane(
            plan["scene"], source.z, times[t], tracking_channel(source)
        )

    # Freeze both anchors before processing so new observations cannot seed a chain.
    requests = defaultdict(list)
    for i, track in enumerate(tracks):
        observed = sorted(track)
        for left, right in zip(observed, observed[1:]):
            if right - left < 2 or abs(times[right] - times[left]) > 13:
                continue
            a, b = track[left], track[right]
            pa, pb = [(np.array([o["x"], o["y"]]) + 0.5) * scale - 0.5 for o in (a, b)]
            ra, rb = a["r"] * scale, b["r"] * scale
            if min(ra, rb) < 5 or max(ra, rb) > 1.22 * min(ra, rb):
                continue
            if np.linalg.norm(pb - pa) > 1.25 * min(ra, rb):
                continue
            reach = int(np.clip(0.5 * min(ra, rb), 4, 24))
            half = int(np.ceil(1.2 * max(ra, rb))) + reach + 3
            for t in range(left + 1, right):
                if frames[t]["reg"] is not None:
                    requests[t].append((i, left, right, pa, pb, ra, rb, reach, half))
    for t in sorted(requests):
        cancel()
        raw = plane(t)
        occupied = [track[t] for track in tracks if t in track]
        proposed = []
        for i, left, right, pa, pb, ra, rb, reach, half in requests[t]:
            weight = (times[t] - times[left]) / (times[right] - times[left])
            expected = pa + (pb - pa) * weight
            radius = ra + (rb - ra) * weight
            current = _tracking_patch(raw, expected, half)
            if current is None:
                continue
            im, origin = current
            locations = []
            scores = []
            for ref, xy, r in ((left, pa, ra), (right, pb, rb)):
                past = _tracking_patch(plane(ref), xy, half)
                if past is None:
                    break
                other, corner = past
                forward = correlation_search(other, im, xy - corner, expected - origin, r, reach)
                if forward is None or forward[1] < 0.86:
                    break
                reverse = correlation_search(im, other, forward[0], xy - corner, r, reach)
                if (
                    reverse is None
                    or reverse[1] < 0.86
                    or np.linalg.norm(reverse[0] - (xy - corner)) > max(1.3, 0.08 * r)
                ):
                    break
                locations.append(forward[0] + origin)
                scores.append(min(forward[1], reverse[1]))
            if len(locations) != 2 or np.linalg.norm(locations[0] - locations[1]) > max(1.6, 0.13 * radius):
                continue
            xy = np.mean(locations, axis=0)
            # Fit in the same native patch. Contrast scaling preserves subpixel coordinates.
            edge = measure_edge(im, *(xy - origin), radius)
            if edge is None:
                continue
            fitted, poly, support, _ = edge
            if support < 0.75 or np.linalg.norm(fitted + origin - xy) > max(1.5, 0.15 * radius):
                continue
            area = cv2.contourArea(poly)
            r = np.sqrt(area / np.pi)
            if not 0.83 * radius <= r <= 1.17 * radius or 2 * r * unit < options.diameter:
                continue
            x, y = (fitted + origin + 0.5) / scale - 0.5
            obj = dict(
                x=x,
                y=y,
                r=r / scale,
                poly=((poly + origin + 0.5) / scale - 0.5).astype("float32"),
                d=2 * r * unit,
                area=area * unit**2,
                quality=100 * min(scores),
                source="前后双帧原图寻回",
                bracket_evidence=(
                    times[left] + 1,
                    times[right] + 1,
                    round(scores[0], 4),
                    round(scores[1], 4),
                ),
            )
            if not any(near(obj, other) for other in occupied):
                proposed.append((i, obj))
        for i, obj in proposed:
            if not any(j != i and near(obj, other) for j, other in proposed):
                tracks[i][t] = obj


def _admit_bracketed(tracks, candidates, plan, cancel):
    """Keep two-sided native matches and corroborated endpoints in ordinary tracks."""
    from guvstudio.imaging import sources as source_io
    from guvstudio.imaging.sources import tracking_channel

    index = {time + 1: t for t, time in enumerate(plan["times"])}
    endpoints = {}
    for i, (track, proposed) in enumerate(zip(tracks, candidates)):
        for t, obj in proposed.items():
            evidence = obj.get("bracket_evidence")
            if not evidence:
                continue
            track[t] = obj
            # These two references already passed reciprocal matching against
            # the observed interior frame. Require an edge on the reference
            # itself before admitting an otherwise optional endpoint.
            for number in evidence[:2]:
                ref = index[number]
                if ref not in track:
                    endpoints.setdefault(ref, {})[i] = proposed[ref]
    src = plan["source"]
    scale = plan["size"] / 976
    for t, refs in sorted(endpoints.items()):
        cancel()
        raw = source_io.source_data(src).plane(plan["scene"], src.z, plan["times"][t], tracking_channel(src))
        for i, obj in refs.items():
            xy = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
            r = obj["r"] * scale
            patch = _tracking_patch(raw, xy, int(np.ceil(1.4 * r)) + 5)
            if patch is None:
                continue
            im, origin = patch
            edge = measure_edge(im, *(xy - origin), r)
            if (
                edge is not None
                and edge[2] >= 0.75
                and np.linalg.norm(edge[0] + origin - xy) <= max(1.5, 0.15 * r)
            ):
                tracks[i][t] = obj


def complete_tracking(frames, tracks, plan, options, cancel, on_sequence=None, on_tracking_frame=None):
    """Complete enrolled tracks, retaining optional proposals for the audit."""
    if len(frames) < 2 or not tracks:
        return tracks
    from guvstudio.tracking.reidentification import resume_dormant

    if options.candidate_mode == "free_outline":
        resume_dormant(frames, tracks, plan, options, cancel)
        return tracks
    candidates = tracks if options.verified_tracking else [dict(track) for track in tracks]
    verified_recovery(frames, candidates, plan, options, cancel)
    if candidates is not tracks:
        _admit_bracketed(tracks, candidates, plan, cancel)
    resume_dormant(frames, tracks, plan, options, cancel)
    if options.scale_tracking:
        from guvstudio.tracking.scale_tracking import scale_tracking

        scale_tracking(frames, tracks, plan, options, cancel)
    if options.local_tracking:
        from guvstudio.tracking.local_tracking import recover_local

        local_progress = partial(on_tracking_frame, "原位邻域寻回") if on_tracking_frame is not None else None
        recover_local(frames, tracks, plan, options, cancel, local_progress)
    if options.sequence_tracking and any(len(track) < len(frames) for track in tracks):
        if on_sequence:
            on_sequence()
        from guvstudio.tracking.sequence_continuity import complete_sequence

        complete_sequence(frames, tracks, plan, options, cancel, progress=on_tracking_frame)
    if candidates is tracks or not options.auto_review:
        return tracks
    # The audit should always see the actual accepted location. Discard an
    # unaccepted suggestion if another enrolled ID occupies that position.
    accepted = {}
    for track in tracks:
        for t, obj in track.items():
            accepted.setdefault(t, []).append(obj)
    for track, proposed in zip(tracks, candidates):
        for t in proposed.keys() - track.keys():
            if any(near(proposed[t], obj) for obj in accepted.get(t, ())):
                del proposed[t]
        proposed.update(track)
    return candidates
