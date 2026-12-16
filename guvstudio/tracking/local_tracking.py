"""Reacquire a textured GUV close to its last trusted, field-registered position."""

from functools import lru_cache

import cv2
import numpy as np

from guvstudio.tracking.recovery import near
from guvstudio.tracking.scale_tracking import _match, _observed_edge, _panel, _profile_edge, _texture, _xy

SOURCE = "原位邻域寻回"


def recover_local(frames, tracks, plan, options, cancel, progress=None):
    from guvstudio.imaging import sources as source_io
    from guvstudio.imaging.sources import spatial_scale, tracking_channel

    if len(frames) < 2 or not tracks:
        return
    scale = plan["size"] / 976
    src = plan["source"]
    unit = spatial_scale(src)
    times = plan["times"]
    original = [dict(tr) for tr in tracks]
    drift = np.zeros((len(frames), 2))
    for t in range(1, len(frames)):
        cancel()
        shifts = [_xy(tr[t]) - _xy(tr[t - 1]) for tr in original if t in tr and t - 1 in tr]
        drift[t] = drift[t - 1] + (np.median(shifts, axis=0) * scale if len(shifts) >= 3 else 0.0)

    @lru_cache(maxsize=3)
    def raw(t):
        return source_io.source_data(src).plane(plan["scene"], src.z, times[t], tracking_channel(src))

    def make_reference(i, t):
        obj = original[i][t]
        xy = (_xy(obj) + 0.5) * scale - 0.5
        r = obj["r"] * scale
        image = raw(t)
        edge = _observed_edge(image, xy, r)
        if edge is None:
            edge = _profile_edge(image, obj, scale, unit, src.membrane is not None, "auto")
        if edge is None:
            return None
        xy, r, _, landmark, _ = edge
        signature = _texture(image, xy, r)
        if signature is None:
            return None
        step = max(1.0, r / 18)
        panel = _panel(image, xy, r, step)
        return (xy, r, landmark, signature, step, panel) if panel is not None else None

    def find(ref, t, base):
        if frames[t]["reg"] is None:
            return None
        old, r, landmark, texture, step, panel = base
        expected = old + drift[t] - drift[ref]
        image = raw(t)
        h, w = image.shape
        if min(*expected, w - 1 - expected[0], h - 1 - expected[1]) < r:
            return None
        # Search the membrane and its lumen together after local normalization.
        # Compare two-way matches to the fixed pre-gap image for every frame.
        target = _panel(image, expected, 1.32 * r, step)
        if target is None:
            return None
        reach = max(3, int(np.ceil(0.52 * r / step)))
        best = None
        for ratio in (0.83, 0.91, 1.0, 1.09, 1.19):
            m = _match(panel, target, r / step, ratio, reach)
            if m is not None and (best is None or m[1] > best[0]):
                best = m[1], expected + (m[0] - target[1]) * step, ratio
        if best is None or best[0] < 0.90:
            return None
        score, xy, ratio = best
        if isinstance(landmark, str):
            x, y = (xy + 0.5) / scale - 0.5
            seed = dict(x=x, y=y, r=ratio * r / scale, poly=None)
            edge = _profile_edge(image, seed, scale, unit, src.membrane is not None, landmark)
        else:
            edge = _observed_edge(image, xy, r * ratio, landmark)
        if edge is None:
            return None
        pos, r2, poly, sign, support = edge
        actual = r2 / r
        distance = np.linalg.norm(pos - expected) / r
        if (
            distance > 0.50
            or not 0.80 <= actual <= 1.22
            or abs(np.log(actual / ratio)) > 0.09
            or np.linalg.norm(pos - xy) > max(1.6, 0.12 * r2)
            or 2 * r2 * unit < options.diameter
        ):
            return None
        fresh = _texture(image, pos, r2)
        if fresh is None:
            return None
        texture_score = float(np.clip(texture @ fresh, -1, 1))
        if texture_score < 0.82:
            return None
        cropped = _panel(image, pos, r2, step)
        if cropped is None:
            return None
        reverse = _match(cropped, panel, r2 / step, 1 / actual, reach)
        if (
            reverse is None
            or reverse[1] < 0.90
            or np.linalg.norm(reverse[0] - panel[1]) * step > max(1.7, 0.11 * r)
        ):
            return None
        x, y = (pos + 0.5) / scale - 0.5
        quality = float(min(1.0, score, reverse[1]))
        return dict(
            x=x,
            y=y,
            r=r2 / scale,
            d=2 * r2 * unit,
            area=cv2.contourArea(poly) * unit**2,
            poly=((poly + 0.5) / scale - 0.5).astype("float32"),
            source=SOURCE,
            quality=100 * quality,
            native_edge_support=float(support),
            native_edge_landmark={
                "rim": "原图膜峰",
                "disk": "原图强度边缘",
                1: "原图梯度（向外变亮）",
                -1: "原图梯度（向外变暗）",
            }[sign],
            local_tracking_evidence=(times[ref] + 1, float(distance), float(actual), quality, texture_score),
        )

    def conflict(i, t, obj, ref, base):
        others = [tr[t] for j, tr in enumerate(tracks) if i != j and t in tr]
        if any(near(obj, other) for other in others):
            return True
        # Reject an independently detected, unassigned alternative in reach of
        # the reference. Claiming the closer of two similar circles can swap IDs.
        old, r, _, texture, _, _ = base
        predicted = old + drift[t] - drift[ref]
        for cand in frames[t]["objects"]:
            pos = (_xy(cand) + 0.5) * scale - 0.5
            rad = cand["r"] * scale
            if not 0.74 * r <= rad <= 1.30 * r or np.linalg.norm(pos - predicted) > 2.5 * r:
                continue
            if near(obj, cand) or any(near(cand, other) for other in others):
                continue
            alternative = _texture(raw(t), pos, rad)
            if alternative is None or float(texture @ alternative) >= 0.70:
                return True
        return False

    previous = [None] * len(tracks)
    # One template (including a failed fit) per open gap. It stays valid until
    # that ID has a new independent observation, however many other IDs are active.
    references = {}
    lookahead = {}
    for t, frame in enumerate(frames):
        cancel()
        if progress is not None:
            progress(t + 1, len(frames), times[t] + 1)
        checked, lookahead = lookahead, {}
        proposals = []
        for i, tr in enumerate(original):
            if i % 32 == 0:
                cancel()
            if t in tr:
                previous[i] = t
                references.pop(i, None)
                continue
            ref = previous[i]
            if ref is None or frame["reg"] is None:
                continue
            if i not in references:
                references[i] = make_reference(i, ref)
            base = references[i]
            if base is None:
                continue
            # A next-frame image match remains valid on this frame, but its
            # competition with other tracks must be evaluated against current state.
            candidate = checked[i] if i in checked else find(ref, t, base)
            if candidate is None or conflict(i, t, candidate, ref, base):
                continue
            # For the first observation of an episode, a second observed image
            # must independently support the match. Follow-ups retain the same
            # fixed anchor rather than using their own output as the new template.
            continuing = tracks[i].get(t - 1, {}).get("source") == SOURCE
            follow = None
            if not continuing:
                if t + 1 >= len(frames):
                    continue
                follow = find(ref, t + 1, base)
                lookahead[i] = follow
                if follow is None or conflict(i, t + 1, follow, ref, base):
                    continue
                if t + 1 in tr and not near(follow, tr[t + 1]):
                    continue
                delta = (_xy(follow) - _xy(candidate)) * scale - (drift[t + 1] - drift[t])
                if np.linalg.norm(delta) > max(2.0, 0.40 * candidate["r"] * scale):
                    continue
            proposals.append((i, candidate, follow))
        for i, candidate, follow in proposals:
            if not any(
                i != j
                and (
                    near(candidate, other)
                    or (follow is not None and ahead is not None and near(follow, ahead))
                )
                for j, other, ahead in proposals
            ):
                tracks[i][t] = candidate
