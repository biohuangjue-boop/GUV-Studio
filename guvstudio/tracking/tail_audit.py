"""Non-destructive evidence for a track ending before the last frame.

Use locator registration planes plus native locator patches for small targets. Nothing here can create observations or change IDs.
"""

from dataclasses import dataclass
from math import hypot

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.core.geometry import SIDE, track_guv_id

VERSION = 1


@dataclass(frozen=True)
class Point:
    x: float
    y: float
    r: float


def _probes(last, stop):
    """Check the first six frames, then sample the rest including the end."""
    first = list(range(last + 1, min(stop, last + 7)))
    if last + 7 < stop:
        first.extend(sorted(set(np.linspace(last + 7, stop - 1, 6, dtype=int).tolist())))
    return first


def _drift(frames):
    cumulative = [(0.0, 0.0)]
    for a, b in zip(frames, frames[1:]):
        same = a.keys() & b.keys()
        x, y = cumulative[-1]
        if len(same) >= 3:
            x += float(np.median([b[k].x - a[k].x for k in same]))
            y += float(np.median([b[k].y - a[k].y for k in same]))
        cumulative.append((x, y))
    return cumulative


def _inside(x, y, radius, bounds):
    return radius <= x < bounds[0] - radius and radius <= y < bounds[1] - radius


def _patch(image, x, y, half, side):
    step = 2 * half / (side - 1)
    matrix = np.array(((step, 0, x - half), (0, step, y - half)), dtype=np.float32)
    return cv2.warpAffine(image, matrix, (side, side), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)


def _match(template, contrast, image, x, y, radius):
    # Fixed cost regardless of original image size. Search a small displacement
    # at three scales, preserving asymmetry (e.g. rods) in the template.
    best, ratio = -1.0, 0.0
    for factor in (1.0, 0.88, 1.12):
        patch = _patch(image, x, y, radius * 1.7 * factor, 35)
        score = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)
        _, peak, _, (i, j) = cv2.minMaxLoc(score)
        relative = float(patch[j : j + 25, i : i + 25].std()) / contrast
        if relative >= 0.25:
            best = max(best, peak)
        ratio = max(ratio, relative)
    return best, ratio


def _native_scores(item, histories, positions, images, bounds, drift, cancel):
    """Recover detail lost in downsampling. Read each needed plane at most once."""
    from collections import defaultdict

    from guvstudio.core.runtime import tracking_plane

    if "source" not in item or "locator" not in item:
        return {}
    schedule = defaultdict(list)
    scale = item["size"] / next(im for im in images if im is not None).shape[1]
    for key, times in histories.items():
        last = times[-1]
        p = positions[last][key]
        if len(times) < 2 or images[last] is None or p.r >= 4 or p.r * scale < 5:
            continue
        for t in [last, *_probes(last, len(images))]:
            if images[t] is None:
                continue
            x = p.x + drift[t][0] - drift[last][0]
            y = p.y + drift[t][1] - drift[last][1]
            if not _inside(x, y, 1.91 * p.r, bounds):
                break
            schedule[t].append((key, (x + 0.5) * scale - 0.5, (y + 0.5) * scale - 0.5, p.r * scale))
    templates, scores = {}, {}
    for t in sorted(schedule):
        cancel()
        raw = tracking_plane(item, t, item["locator"])
        if raw is None:
            continue
        for key, x, y, radius in schedule[t]:
            anchor = t == histories[key][-1]
            if not anchor and key not in templates:
                continue
            width = int(np.ceil(2 * radius)) + 3
            x0, y0 = max(0, int(x) - width), max(0, int(y) - width)
            cut = raw[y0 : int(y) + width + 1, x0 : int(x) + width + 1].astype("float32")
            smooth = cv2.GaussianBlur(cut, (0, 0), 0.85)
            cx, cy = x - x0, y - y0
            if anchor:
                template = _patch(smooth, cx, cy, 1.2 * radius, 25)
                contrast = float(template.std())
                noise = float(np.median(np.abs(cut - smooth)))
                if np.isfinite(contrast) and contrast > max(1e-6, 1.7 * noise):
                    templates[key] = template, contrast
                    scores[key] = {}
            else:
                scores[key][t] = _match(*templates[key], smooth, cx, cy, radius)
    return scores


def _assess(key, times, images, positions, trees, drift, bounds, numbers, flat, native):
    last = times[-1]
    p = positions[last][key]
    probes = _probes(last, len(images))
    row = dict(last=numbers[last], frame=numbers[probes[0]], checked=[], similar=0, status="uncertain")
    if not _inside(p.x, p.y, 1.3 * p.r, bounds):
        return dict(row, status="edge")
    if len(times) < 2 or images[last] is None:
        return row
    if native is not None:
        row["native"] = True
    else:
        if p.r < 4:
            return row
        template = _patch(images[last], p.x, p.y, 1.2 * p.r, 25)
        contrast = float(template.std())
        if contrast < 3:
            return row
    prev = times[-2]
    q = positions[prev][key]
    slow = (
        hypot(p.x - q.x - drift[last][0] + drift[prev][0], p.y - q.y - drift[last][1] + drift[prev][1])
        < 0.45 * p.r
    )
    before = positions[last]
    evidence = []
    isolated = not any(k != key and hypot(v.x - p.x, v.y - p.y) < 1.2 * p.r + v.r for k, v in before.items())
    for t in probes:
        image = images[t]
        if image is None:
            continue
        x = p.x + drift[t][0] - drift[last][0]
        y = p.y + drift[t][1] - drift[last][1]
        if not _inside(x, y, 1.91 * p.r, bounds):
            row.update(status="edge", frame=numbers[t])
            break
        if native is not None and t not in native:
            continue
        row["checked"].append(numbers[t])
        ids, tree, max_r = trees[t]
        near = []
        if tree is not None:
            for j in tree.query_ball_point((x, y), p.r + max_r):
                k = ids[j]
                v = positions[t][k]
                distance = hypot(v.x - x, v.y - y)
                if distance < p.r + v.r:
                    near.append((k, distance, v.r))
        score, ratio = native[t] if native is not None else _match(template, contrast, image, x, y, p.r)
        evidence.append((t, score, ratio, near))
    if not evidence:
        return row
    similar = [(t, s, near) for t, s, _, near in evidence if s >= 0.74]
    row["similar"] = len(similar)
    # An overlap is evidence of competition, never a license to merge.
    competitors = {k for _, _, _, near in evidence for k, *_ in near}
    for t, s, near in similar:
        if isolated and slow and len(near) == 1:
            k, distance, r = near[0]
            if (
                len(competitors) == 1
                and not any(k in positions[u] for u in times)
                and distance < 0.5 * p.r
                and 0.7 < r / p.r < 1.4
                and s >= 0.82
            ):
                return dict(row, status="other_id", candidateId=k, frame=numbers[t])
    crowded = [t for t, _, _, near in evidence if near]
    if not isolated or crowded:
        return dict(row, status="crowded", frame=numbers[crowded[0]] if crowded else row["frame"])
    if similar:
        t, best, _ = max(similar, key=lambda a: a[1])
        if best >= 0.86 or len(similar) >= 2:
            return dict(row, status="visible", frame=numbers[t])
    if row["status"] == "edge":
        return row
    # Absence is deliberately hard to assert. Require successive valid frames,
    # stable other tracks in the same field and weak contrast at every probe.
    if (
        native is None
        and slow
        and len(evidence) >= 3
        and not any(flat[t] for t in probes)
        and all(numbers[t] == numbers[last] + t - last for t in probes)
        and len(evidence) == len(probes)
        and all(s < 0.45 and ratio < 0.4 for _, s, ratio, _ in evidence)
        and all(len(before.keys() & positions[t].keys()) >= 2 for t in probes)
    ):
        row.update(status="quiet")
    elif not any(positions[t] and not flat[t] for t, *_ in evidence):
        row.update(status="field_loss")
    row["frame"] = numbers[evidence[0][0]]
    return row


def diagnose(item, detected, tracks, frames, cancel):
    """Index by saved ID only. User selection and per-frame masks are irrelevant."""
    images = [f.get("reg") for f in detected]
    result = dict(version=VERSION, tracks={})
    sample = next((a for a in images if a is not None), None)
    if sample is None or len(frames) < 2:
        return result
    factor = sample.shape[1] / SIDE
    bounds = (item["width"] * sample.shape[1] / item["size"], item["height"] * sample.shape[0] / item["size"])
    numbers = [f["sourceFrame"] for f in frames]
    positions = [{} for _ in frames]
    histories = {}
    identities = item.get("open_identity", [])
    for i, track in enumerate(tracks):
        key = track_guv_id(item, i)
        for t, obj in track.items():
            positions[t][key] = Point(
                (obj["x"] + 0.5) * factor - 0.5, (obj["y"] + 0.5) * factor - 0.5, obj["r"] * factor
            )
        if (
            track
            and max(track) < len(frames) - 1
            and not (i < len(identities) and identities[i].get("provisional"))
        ):
            histories[key] = sorted(track)
    if not histories:
        return result
    drift = _drift(positions)
    trees = []
    for pos in positions:
        tree = cKDTree([(p.x, p.y) for p in pos.values()]) if pos else None
        trees.append((list(pos), tree, max((p.r for p in pos.values()), default=0)))
    flat = []
    for im in images:
        if im is None:
            flat.append(True)
        else:
            lo, hi, *_ = cv2.minMaxLoc(im[: int(bounds[1]), : int(bounds[0])])
            flat.append(hi - lo < 3)
    native = _native_scores(item, histories, positions, images, bounds, drift, cancel)
    for key, times in histories.items():
        cancel()
        row = _assess(key, times, images, positions, trees, drift, bounds, numbers, flat, native.get(key))
        row["observed"] = len(times)
        result["tracks"][key] = row
    return result
