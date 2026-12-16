"""Verify an identity bridge and each later internal gap against local image motion."""

from collections import Counter

import cv2
import numpy as np

from guvstudio.tracking.temporal_relink import _COS, _OFF, _SIN, _overlap
from guvstudio.tracking.track_relink import _anchors, _evidence, _xy

_AXIS = np.arange(-67, 68, dtype=np.float32)
_X, _Y = np.meshgrid(_AXIS, _AXIS)
_RING = np.arange(8) * np.pi / 4


def _tile(raw, x, y, unit):
    h, w = raw.shape
    margin = int(np.ceil(68 * unit)) + 2
    l = max(0, int(x) - margin)
    t = max(0, int(y) - margin)
    crop = raw[t : int(y) + margin + 1, l : int(x) + margin + 1]
    if not crop.size:
        return None
    im = cv2.remap(
        crop.astype("float32"),
        (x - l) + unit * _X,
        (y - t) + unit * _Y,
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    low, high = np.percentile(im[31:104, 31:104], [2, 98])
    if not np.isfinite(high - low) or high <= low:
        return None
    return cv2.GaussianBlur(np.uint8(np.clip((im - low) * (255 / (high - low)), 0, 255)), (0, 0), 1.1)


def _fit(im, r, bounds):
    """Refit each Hough candidate to gradient peaks over its whole circumference."""
    circles = cv2.HoughCircles(
        im,
        cv2.HOUGH_GRADIENT,
        1,
        5,
        param1=42,
        param2=17,
        minRadius=max(8, round(0.71 * r)),
        maxRadius=round(1.26 * r),
    )
    if circles is None:
        return None
    gx = cv2.Sobel(im, cv2.CV_32F, 1, 0, ksize=3, scale=0.125)
    gy = cv2.Sobel(im, cv2.CV_32F, 0, 1, ksize=3, scale=0.125)
    noise = max(3.0, 1.6 * float(np.median(np.hypot(gx[33:102, 33:102], gy[33:102, 33:102]))))
    result = []
    direction = np.column_stack((_COS[:, 0], _SIN[:, 0], np.ones(64)))
    for u, v, rad in circles[0]:
        if np.hypot(u - 67, v - 67) > 0.78 * r:
            continue
        for sign in (-1, 1):
            x, y, s = map(float, (u, v, rad))
            for it in range(3):
                px = x + _COS * (s + _OFF)
                py = y + _SIN * (s + _OFF)
                dx = cv2.remap(gx, px, py, cv2.INTER_LINEAR)
                dy = cv2.remap(gy, px, py, cv2.INTER_LINEAR)
                radial = sign * (dx * _COS + dy * _SIN)
                j = np.argmax(radial - 0.15 * np.abs(_OFF), axis=1)
                row = np.arange(64)
                good = (radial[row, j] > noise) & (radial[row, j] > 0.80 * np.hypot(dx[row, j], dy[row, j]))
                if good.sum() < 40:
                    break
                if it < 2:
                    step = np.linalg.lstsq(direction[good], _OFF[j[good]], rcond=None)[0]
                    x += float(step[0])
                    y += float(step[1])
                    s += float(step[2])
                else:
                    bins = good.reshape(8, 8).sum(axis=1)
                    if min(x - bounds[0], y - bounds[1], bounds[2] - x, bounds[3] - y) < s + 1:
                        break
                    if (
                        good.sum() >= 47
                        and np.sum(bins >= 4) >= 7
                        and bins.min() >= 1
                        and 0.69 * r < s < 1.30 * r
                        and np.hypot(x - 67, y - 67) < 0.75 * r
                    ):
                        result.append((float(good.mean()), x, y, s, sign))
    if not result:
        return None
    result.sort(
        key=lambda f: f[0] - 0.16 * np.hypot(f[1] - 67, f[2] - 67) / r - 0.08 * abs(f[3] - r) / r,
        reverse=True,
    )
    best = result[0]
    if any(
        np.hypot(f[1] - best[1], f[2] - best[2]) > 0.45 * r and f[0] >= best[0] - 0.06 for f in result[1:]
    ):
        return None
    return best


def _patch_motion(a, b, limits_a, limits_b):
    # Independently match textured patches around the target. Only distinct,
    # bidirectionally consistent displacements can support a local stage correction.
    offsets = []
    angles = []
    for i, angle in enumerate(_RING):
        x = 67 + round(36 * np.cos(angle))
        y = 67 + round(36 * np.sin(angle))

        def inside(bounds, hx, hy, margin):
            return min(hx - bounds[0], hy - bounds[1], bounds[2] - hx, bounds[3] - hy) >= margin

        if not inside(limits_a, x, y, 25) or not inside(limits_b, x, y, 25):
            continue

        def match(src, dst, u, v):
            t = src[v - 8 : v + 9, u - 8 : u + 9]
            if t.std() < 5:
                return None
            score = cv2.matchTemplate(dst[v - 25 : v + 26, u - 25 : u + 26], t, cv2.TM_CCOEFF_NORMED)
            _, peak, _, (ix, iy) = cv2.minMaxLoc(score)
            if peak < 0.72 or max(abs(ix - 17), abs(iy - 17)) >= 17:
                return None
            score[max(0, iy - 3) : iy + 4, max(0, ix - 3) : ix + 4] = -1
            if peak - score.max() < 0.055:
                return None
            return np.array([ix - 17, iy - 17])

        forward = match(a, b, x, y)
        if forward is None:
            continue
        u, v = (np.array([x, y]) + forward).tolist()
        if not inside(limits_a, u, v, 25) or not inside(limits_b, u, v, 25):
            continue
        reverse = match(b, a, u, v)
        if reverse is not None and np.linalg.norm(forward + reverse) <= 1.5:
            offsets.append(forward)
            angles.append(i)
    if len(offsets) < 3:
        return None
    z = np.array(offsets)
    med = np.median(z, axis=0)
    good = np.linalg.norm(z - med, axis=1) <= 2.5
    angle = np.array(angles)[good]
    if good.sum() < max(3, 0.60 * len(z)) or max(np.diff(np.r_[angle, angle[0] + 8])) > 5:
        return None
    return np.median(z[good], axis=0)


_HANN = cv2.createHanningWindow((135, 135), cv2.CV_32F)
_CS = np.hypot(_X, _Y)
_SECTOR = ((np.arctan2(_Y, _X) + np.pi) * 4 / np.pi).astype(int) % 8


def _context_motion(a, b, limits_a, limits_b):
    def gradient(im):
        smooth = cv2.GaussianBlur(im.astype("float32"), (0, 0), 2.2)
        return cv2.GaussianBlur(
            cv2.magnitude(cv2.Sobel(smooth, cv2.CV_32F, 1, 0), cv2.Sobel(smooth, cv2.CV_32F, 0, 1)),
            (0, 0),
            1.1,
        )

    one, two = gradient(a), gradient(b)
    phase, response = cv2.phaseCorrelate(one.copy(), two.copy(), _HANN)
    coeff = cv2.matchTemplate(two, one[22:113, 22:113], cv2.TM_CCOEFF_NORMED)
    _, peak, _, (u, v) = cv2.minMaxLoc(coeff)
    guesses = []
    if response > 0.12 and np.hypot(*phase) < 20:
        guesses.append(np.array(phase))
    if peak > 0.42 and np.hypot(u - 22, v - 22) < 20:
        guesses.append(np.array([u - 22, v - 22]))
    if not guesses:
        return None

    def check(m):
        dx, dy = np.rint(m).astype(int)
        # Score gradient agreement in the surroundings, excluding the target
        # and replicated padding on both sides of the registration.
        l, t, r, b = limits_a
        l2, t2, r2, b2 = limits_b
        valid = (
            (_CS >= 32)
            & (_CS <= 56)
            & (_X + 67 >= l + 2)
            & (_X + 67 <= r - 2)
            & (_Y + 67 >= t + 2)
            & (_Y + 67 <= b - 2)
        )
        valid &= (
            (np.hypot(_X + dx, _Y + dy) >= 32)
            & (_X + dx + 67 >= l2 + 2)
            & (_X + dx + 67 <= r2 - 2)
            & (_Y + dy + 67 >= t2 + 2)
            & (_Y + dy + 67 <= b2 - 2)
        )
        sectors = []
        for j in range(8):
            iy, ix = np.where(valid & (_SECTOR == j))
            if len(ix) < 90:
                continue
            u = one[iy, ix]
            v = two[iy + dy, ix + dx]
            u = u - u.mean()
            v = v - v.mean()
            den = np.linalg.norm(u) * np.linalg.norm(v)
            if den <= 1e-5:
                continue
            sectors.append((j, float(u @ v / den)))
        matched = [j for j, score in sectors if score > 0.42]
        if len(matched) < 3 or max(np.diff(np.r_[matched, matched[0] + 8])) > 5:
            return -1.0
        return float(np.median([score for _, score in sectors]))

    winners = sorted(((check(g), i) for i, g in enumerate(guesses)), reverse=True)
    best, i = winners[0]
    if best < 0.46:
        # In sparse or near-border fields the surroundings can lack three
        # usable sectors. Require agreement between phase displacement and
        # reciprocal, unique gradient-template matches on the full crop.
        if (
            len(guesses) != 2
            or response < 0.27
            or peak < 0.49
            or np.linalg.norm(guesses[0] - guesses[1]) > 2.8
        ):
            return None

        def unique(response_map, x, y, top):
            response_map[max(0, y - 3) : y + 4, max(0, x - 3) : x + 4] = -1
            return top - response_map.max() >= 0.035

        if not unique(coeff, u, v, peak):
            return None
        reverse = cv2.matchTemplate(one, two[22:113, 22:113], cv2.TM_CCOEFF_NORMED)
        _, high, _, (rx, ry) = cv2.minMaxLoc(reverse)
        if high < 0.49 or np.hypot(u + rx - 44, v + ry - 44) > 2 or not unique(reverse, rx, ry, high):
            return None
        return guesses[0]
    if len(winners) > 1 and best - winners[1][0] < 0.10 and np.linalg.norm(guesses[0] - guesses[1]) > 3:
        return None
    return guesses[i]


def _motion(a, b, limits_a, limits_b):
    m = _patch_motion(a, b, limits_a, limits_b)
    return m if m is not None else _context_motion(a, b, limits_a, limits_b)


def _points(a, b, obs, times, drifts, scale):
    if times[b] - times[a] != b - a:
        return None
    first, last = obs[a], obs[b]
    unit = min(first["r"], last["r"]) * scale / 22
    if unit < 0.19:
        return None
    p0 = _xy(first) - drifts[a]
    p1 = _xy(last) - drifts[b]
    points = []
    for t in range(a, b + 1):
        f = (t - a) / (b - a)
        if t in obs:
            o = obs[t]
            xy = _xy(o)
            r = o["r"]
        else:
            xy = p0 + f * (p1 - p0) + drifts[t]
            r = first["r"] + f * (last["r"] - first["r"])
        x, y = (xy + 0.5) * scale - 0.5
        points.append((t, float(x), float(y), float(r * scale), float(unit)))
    return points


def _score(window, tiles, drifts, scale):
    if len(window) < 2:
        return None
    previous = None
    fits = []
    motions = []
    overlaps = []
    for k in window:
        if k not in tiles:
            return None
        im, f, limits = tiles[k]
        t, x, y, r, unit = k
        if previous is not None:
            old, oldfit, oldlimits = tiles[previous]
            motion = _motion(old, im, oldlimits, limits)
            if motion is None:
                step = (drifts[t] - drifts[previous[0]]) * scale
                motion = (step + np.array(previous[1:3]) - np.array([x, y])) / unit
            translated = (f[0], oldfit[1] + motion[0], oldfit[2] + motion[1], oldfit[3], oldfit[4])
            dice = _overlap(translated, f)
            if dice < 0.78:
                return None
            overlaps.append(dice)
            motions.append(motion)
        fits.append(f)
        previous = k
    residual = np.linalg.norm(np.array(fits[-1][1:3]) - np.array(fits[0][1:3]) - sum(motions)) / min(
        fits[0][3], fits[-1][3]
    )
    score = float(np.exp(np.mean(np.log(overlaps))))
    if score < 0.85:
        return None
    return (
        score,
        float(min(overlaps)),
        float(residual),
        float(1 - min(fits[0][3], fits[-1][3]) / max(fits[0][3], fits[-1][3])),
    )


def supplement(props, tracks, plan, drifts, indices, check):
    from guvstudio.core.geometry import SIDE
    from guvstudio.imaging import sources as source_io
    from guvstudio.tracking.track_gap_lap import DUMMY, _slot

    times = plan["times"]
    scale = plan["size"] / SIDE
    jobs = {}
    occupied = Counter()
    claims = Counter()
    for i, p in enumerate(props):
        owner = tracks.get(p["old"])
        frag = tracks[p["fragment"]]
        if owner is None or owner.tentative:
            continue
        if owner.hits.keys() & frag.hits.keys():
            continue
        slot = _slot(owner, frag)
        if slot is None:
            continue
        if not p["blocked"]:
            occupied[slot] += 1
            claims[frag.number] += 1
        if frag.possible and frag.possible != {owner.number}:
            continue
        if p["blocked"] not in (
            None,
            "fragment_discontinuity",
            "unclear_boundary",
            "outside_envelope",
            "missing_image",
            "unverified_window",
        ):
            continue
        if p["blocked"] is None and p["similarity"] >= 0.80:
            continue
        if p["gap"] is None or p["gap"] > 3 or p["shift"] is None or p["shift"] > 1.1:
            continue
        geo = {}
        why = _evidence(
            geo, owner, frag, times, drifts, indices, lambda *k: (DUMMY, True), check, max_fragment_step=5
        )
        if why or geo["gap"] > 3 or geo["shift"] > 1.1 or geo["sizeChange"] > 0.30:
            continue
        anchors, _ = _anchors(owner, frag, times)
        if not anchors or any(abs(times[a] - times[b]) > 4 for a, b in anchors):
            continue
        seq = sorted(frag.hits)
        gaps = [(a, b) for a, b in zip(seq, seq[1:]) if times[b] - times[a] > 1]
        if len(gaps) > 6:
            continue
        spans = [(min(a, b), max(a, b)) for a, b in anchors] + gaps
        measured = {**owner.hits, **frag.hits}
        # A one-step bridge needs a third raw frame supporting the same boundary.
        if (
            all(b - a < 2 for a, b in spans[: len(anchors)])
            and len({t for pair in anchors for t in pair}) < 3
        ):
            a, b = spans[0]
            if a - 1 in measured and times[a] - times[a - 1] == 1:
                spans.append((a - 1, a))
            elif b + 1 in measured and times[b + 1] - times[b] == 1:
                spans.append((b, b + 1))
            else:
                continue
        windows = [_points(a, b, measured, times, drifts, scale) for a, b in spans]
        if all(windows):
            jobs[i] = (slot, frag.number, len(anchors), windows)
    candidates = Counter(v[0] for v in jobs.values())
    children = Counter(v[1] for v in jobs.values())
    jobs = {
        i: v
        for i, v in jobs.items()
        if candidates[v[0]] == children[v[1]] == 1
        and occupied[v[0]] <= int(props[i]["blocked"] is None)
        and claims[v[1]] <= int(props[i]["blocked"] is None)
    }
    if not jobs:
        return
    src = plan["source"]
    data = source_io.source_data(src)
    channels = list(dict.fromkeys([plan["locator"], src.egfp, *plan["channels"]]))[:2]
    if src.membrane == plan["locator"] or getattr(src, "locator_channel", None) is not None:
        channels = [plan["locator"]]
    # Protect every previously usable identity under slider replay, including
    # alternative thresholds. A new connection may only join disjoint histories.
    parents = {}
    used = {}

    def root(n):
        while n in parents:
            n = parents[n]
        return n

    def join(old, child):
        a, b = root(old), root(child)
        if a == b:
            return False
        first = used.get(a, tracks[a].hits.keys())
        second = used.get(b, tracks[b].hits.keys())
        if not first.isdisjoint(second):
            return False
        used[a] = set(first) | set(second)
        used.pop(b, None)
        parents[b] = a
        return True

    for p in props:
        if p["blocked"] is None:
            join(p["old"], p["fragment"])
    # Bound the number of 135x135 tiles held at once, even in dense long films.
    chunk = {}
    count = 0
    for i, job in jobs.items():
        size = sum(map(len, job[3]))
        if count + size > 900:
            _check_batch(chunk, channels, data, src, plan, times, scale, drifts, props, join, check)
            chunk = {}
            count = 0
        chunk[i] = job
        count += size
    if chunk:
        _check_batch(chunk, channels, data, src, plan, times, scale, drifts, props, join, check)


def _check_batch(jobs, channels, data, src, plan, times, scale, drifts, props, join, check):
    from guvstudio.core.runtime import tracking_plane

    for c in channels:
        if not jobs:
            break
        keys = sorted({k for _, _, _, windows in jobs.values() for win in windows for k in win})
        # Release each native plane after its requested local tiles are extracted.
        tiles = {}
        prev = None
        for k in keys:
            t, x, y, r, unit = k
            if prev != t:
                prev = t
                raw = None
                check()
                if plan["availability"][t].get(c, "missing") is None:
                    try:
                        raw = tracking_plane(plan, t, c)
                    except (OSError, ValueError, IndexError, KeyError):
                        pass
            if raw is None:
                continue
            im = _tile(raw, x, y, unit)
            if im is None:
                continue
            bounds = (
                max(0, 67 - x / unit),
                max(0, 67 - y / unit),
                min(134, 67 + (raw.shape[1] - 1 - x) / unit),
                min(134, 67 + (raw.shape[0] - 1 - y) / unit),
            )
            f = _fit(im, r / unit, bounds)
            if f:
                tiles[k] = (im, f, bounds)
        for i, (_, _, anchors, windows) in list(jobs.items()):
            check()
            scores = [_score(win, tiles, drifts, scale) for win in windows]
            if not all(scores):
                continue
            p = props[i]
            score = min(s[0] for s in scores)
            shift = max(s[2] for s in scores[:anchors])
            size = max(s[3] for s in scores[:anchors])
            if p["blocked"] is None and (
                score <= p["similarity"] or shift > p["shift"] or size > p["sizeChange"]
            ):
                continue
            if p["blocked"] is not None and not join(p["old"], p["fragment"]):
                continue
            p["temporalEvidence"] = dict(
                method="local_motion_rim",
                channel=c,
                frames=sorted({times[k[0]] + 1 for win in windows for k in win}),
                windows=[[times[k[0]] + 1 for k in win] for win in windows],
                similarity=score,
                minimumOverlap=min(s[1] for s in scores),
                endpointSimilarity=p["similarity"],
                detectorShift=p["shift"],
                detectorSizeChange=p["sizeChange"],
            )
            p.update(
                blocked=None, similarity=score, shift=shift, sizeChange=size, certification="verified_bridge"
            )
            del jobs[i]
