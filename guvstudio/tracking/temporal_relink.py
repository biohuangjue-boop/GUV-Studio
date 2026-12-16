"""Verify short, isolated identity gaps using the original pixels through the gap."""

from collections import Counter, defaultdict

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.tracking.track_relink import _anchors, _xy

# Estimate a local circle in a fixed-size window irrespective of the acquisition
# scale. Evaluate the radial gradient separately in eight angular sectors.
_GRID = np.arange(85, dtype=np.float32) - 42
_U, _V = np.meshgrid(_GRID, _GRID)
_A = (np.arange(64, dtype=np.float32) * 2 * np.pi / 64)[:, None]
_COS, _SIN = np.cos(_A), np.sin(_A)
_OFF = np.arange(-3, 4, dtype=np.float32)


def extra_sources(tracks, times, drifts, candidates, check):
    """Look back for an ended track even when the returning fragment has only one observation."""
    ends = defaultdict(list)
    for track in tracks:
        if track.tentative or len(track.hits) < 2:
            continue
        t = max(track.hits)
        obs = track.hits[t]
        ends[t].append((track.number, _xy(obs) - drifts[t], obs["r"]))
    trees = {t: (cKDTree([row[1] for row in group]), group) for t, group in ends.items()}
    extra = set()
    for track in tracks:
        b = min(track.hits)
        if not b:
            continue
        check()
        obs = track.hits[b]
        xy = _xy(obs) - drifts[b]
        r = obs["r"]
        if r <= 0:
            continue
        for a in range(b - 1, -1, -1):
            if times[b] - times[a] > 4:
                break
            if a not in trees:
                continue
            tree, rows = trees[a]
            for j in tree.query_ball_point(xy, 0.60 * r):
                old, pos, ra = rows[j]
                if old in candidates.get(track.number, ()) or (track.possible and old not in track.possible):
                    continue
                if min(ra, r) >= 0.75 * max(ra, r) and np.linalg.norm(xy - pos) <= 0.60 * min(ra, r):
                    candidates.setdefault(track.number, set()).add(old)
                    extra.add((old, track.number))
    return extra


def _circle(image, x, y, r):
    if r < 3.5:
        return None
    scale = r / 23
    # BORDER_REPLICATE is only for padding. Every accepted perimeter must be
    # fully inside the native image, including the pixels used for gradients.
    reach = int(np.ceil(43 * scale)) + 2
    left = max(0, int(x) - reach)
    top = max(0, int(y) - reach)
    crop = image[top : int(y) + reach + 1, left : int(x) + reach + 1]
    if crop.size == 0:
        return None
    tile = cv2.remap(
        crop.astype("float32"),
        (x - left + scale * _U).astype("float32"),
        (y - top + scale * _V).astype("float32"),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    lo, hi = np.percentile(tile, [3, 98])
    if not np.isfinite(hi - lo) or hi <= lo:
        return None
    norm = np.uint8(np.clip((tile - lo) * (255 / (hi - lo)), 0, 255))
    im = cv2.GaussianBlur(norm, (0, 0), 1.3)
    circles = cv2.HoughCircles(im, cv2.HOUGH_GRADIENT, 1, 6, param1=46, param2=16, minRadius=16, maxRadius=30)
    if circles is None:
        return None
    gx = cv2.Sobel(im, cv2.CV_32F, 1, 0, ksize=3, scale=0.125)
    gy = cv2.Sobel(im, cv2.CV_32F, 0, 1, ksize=3, scale=0.125)
    noise = max(2.0, float(np.median(np.hypot(gx, gy))))
    fits = []
    for u, v, rad in circles[0]:
        if np.hypot(u - 42, v - 42) > 12:
            continue
        cx = x + (u - 42) * scale
        cy = y + (v - 42) * scale
        radius = rad * scale
        if min(cx, cy, image.shape[1] - 1 - cx, image.shape[0] - 1 - cy) < radius + 3 * scale:
            continue
        px = u + _COS * (rad + _OFF)
        py = v + _SIN * (rad + _OFF)
        dx = cv2.remap(gx, px, py, cv2.INTER_LINEAR)
        dy = cv2.remap(gy, px, py, cv2.INTER_LINEAR)
        deriv = dx * _COS + dy * _SIN
        for sign in (-1, 1):
            ix = np.argmax(sign * deriv, axis=1)
            j = np.arange(len(ix))
            peak = sign * deriv[j, ix]
            supported = (peak >= max(3.0, 1.7 * noise)) & (peak >= 0.78 * np.hypot(dx[j, ix], dy[j, ix]))
            sectors = supported.reshape(8, 8).sum(axis=1)
            if supported.sum() >= 44 and np.sum(sectors >= 4) >= 7 and sectors.min() >= 1:
                fits.append((float(supported.mean()), float(cx), float(cy), float(radius), int(sign)))
    if not fits:
        return None
    fits.sort(reverse=True)
    best = fits[0]
    if any(np.hypot(f[1] - best[1], f[2] - best[2]) > 0.27 * r for f in fits[1:]):
        return None
    return best


def _overlap(first, second):
    # Dice overlap between two measured circular interiors after stage drift correction.
    _, x, y, r, _ = first
    _, u, v, s, _ = second
    d = np.hypot(x - u, y - v)
    if d <= abs(r - s):
        return 2 * min(r, s) ** 2 / (r * r + s * s)
    if d >= r + s:
        return 0.0
    angle = lambda value: np.arccos(np.clip(value, -1.0, 1.0))
    area = (
        r * r * angle((d * d + r * r - s * s) / (2 * d * r))
        + s * s * angle((d * d + s * s - r * r) / (2 * d * s))
        - 0.5 * np.sqrt(max(0.0, (-d + r + s) * (d + r - s) * (d - r + s) * (d + r + s)))
    )
    return float(2 * area / (np.pi * (r * r + s * s)))


def _window(owner, fragment, times, drifts):
    edges, _ = _anchors(owner, fragment, times)
    if not edges:
        return None
    # Include short internal gaps in the verification window before merging
    # the complete fragment. Limit long windows to the original assignment.
    hits = sorted(fragment.hits)
    gaps = [(a, b) for a, b in zip(hits, hits[1:]) if times[b] - times[a] > 1]
    if any(times[b] - times[a] > 4 for a, b in gaps):
        return None
    edges = edges + gaps
    observed = {**owner.hits, **fragment.hits}
    first = min(min(a, b) for a, b in edges)
    last = max(max(a, b) for a, b in edges)
    if last - first > 9:
        return None
    if last - first < 2 and first - 1 in observed and times[first] - times[first - 1] == 1:
        first -= 1
    if last - first < 2 and last + 1 in observed and times[last + 1] - times[last] == 1:
        last += 1
    if last - first < 2 or times[last] - times[first] != last - first:
        return None
    known = [t for t in range(first, last + 1) if t in observed]
    if len(known) < 2:
        return None
    geometry = np.array([[*(_xy(observed[t]) - drifts[t]), observed[t]["r"]] for t in known])
    if geometry[:, 2].min() <= 0 or geometry[:, 2].min() < 0.75 * geometry[:, 2].max():
        return None
    step = np.linalg.norm(np.diff(geometry[:, :2], axis=0), axis=1)
    if np.any(step > 0.80 * np.minimum(geometry[:-1, 2], geometry[1:, 2])):
        return None
    window = np.arange(first, last + 1)
    center = np.column_stack([np.interp(window, known, geometry[:, j]) for j in range(3)])
    center[:, :2] += np.asarray(drifts)[window]
    return [(int(t), *map(float, row)) for t, row in zip(window, center)]


def verify(proposals, edges, tracks, plan, drifts, check):
    from guvstudio.core.geometry import SIDE
    from guvstudio.core.runtime import tracking_plane

    slots = Counter(slot for slot, _ in edges.values())
    fragments = Counter(fragment for _, fragment in edges.values())
    windows = {}
    for i, (slot, n) in edges.items():
        p = proposals[i]
        if slot is None or slots[slot] != 1 or fragments[n] != 1:
            continue
        if p["blocked"] not in (
            None,
            "unclear_boundary",
            "outside_envelope",
            "missing_image",
            "unverified_window",
        ):
            continue
        if p["blocked"] is None and p["similarity"] >= 0.90:
            continue
        if p["gap"] > 3 or p["shift"] > 0.80 or p["sizeChange"] > 0.25:
            continue
        points = _window(tracks[p["old"]], tracks[n], plan["times"], drifts)
        if points:
            windows[i] = points
    if not windows:
        return
    source = plan["source"]
    loc = plan["locator"]
    scale = plan["size"] / SIDE
    channels = list(dict.fromkeys([loc, source.egfp, *plan.get("channels", [])]))[:2]
    if getattr(source, "locator_channel", None) is not None:
        channels = [loc]
    for c in channels:
        if not windows:
            break
        # Read each required raw frame once per channel, shared across all candidates.
        keys = sorted({key for window in windows.values() for key in window})
        vectors = {}
        previous = None
        for key in keys:
            t, x, y, r = key
            if t != previous:
                check()
                previous = t
                raw = None
                if plan["availability"][t].get(c, "missing") is None:
                    try:
                        raw = tracking_plane(plan, t, c)
                    except (OSError, ValueError, KeyError, IndexError):
                        pass
            vectors[key] = (
                _circle(raw, (x + 0.5) * scale - 0.5, (y + 0.5) * scale - 0.5, r * scale)
                if raw is not None
                else None
            )
        for i, window in list(windows.items()):
            if any(vectors[k] is None for k in window):
                continue
            shapes = []
            for k in window:
                support, x, y, r, sign = vectors[k]
                dx, dy = drifts[k[0]] * scale
                shapes.append((support, x - dx, y - dy, r, sign))
            overlaps = [_overlap(a, b) for a, b in zip(shapes, shapes[1:])]
            if min(overlaps) < 0.65:
                continue
            score = float(np.exp(np.mean(np.log(overlaps))))
            p = proposals[i]
            if p["blocked"] is not None or score > p["similarity"]:
                p["temporalEvidence"] = dict(
                    method="native_circle_dice",
                    minimumRimCoverage=min(row[0] for row in shapes),
                    minimumOverlap=min(overlaps),
                    channel=c,
                    frames=[plan["times"][k[0]] + 1 for k in window],
                    similarity=score,
                    endpointSimilarity=p["similarity"],
                )
                p.update(similarity=score, blocked=None)
                del windows[i]
