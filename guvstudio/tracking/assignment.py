import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import linear_sum_assignment

cv2.setNumThreads(1)
WIN = cv2.createHanningWindow((488, 488), cv2.CV_32F)
DIS = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
DIS.setFinestScale(1)
ANGLE = np.linspace(0, 2 * np.pi, 12, endpoint=False)
RING = np.stack((np.cos(ANGLE), np.sin(ANGLE)), axis=-1)


def get_flow(first, second):
    def high_pass(im):
        f = im.astype("float32")
        return f - cv2.GaussianBlur(f, (0, 0), 8)

    shift, response = cv2.phaseCorrelate(high_pass(first), high_pass(second), WIN)
    shift = np.asarray(shift, "float32")
    if response < 0.19 or np.linalg.norm(shift) > 55:
        shift = np.zeros(2, "float32")
    affine = np.array([[1, 0, -shift[0]], [0, 1, -shift[1]]], "float32")
    aligned = cv2.warpAffine(second, affine, (488, 488), borderMode=cv2.BORDER_REFLECT_101)
    flow = DIS.calc(first, aligned, None)
    return flow + shift, response


def predict(flow, pos, radii):
    xy = ((pos - 0.5) / 2)[:, None, :] + radii[:, None, None] / 2 * RING[None, :, :] * 0.78
    xy = np.concatenate([xy, ((pos - 0.5) / 2)[:, None, :]], axis=1).astype("float32")
    delta = 2 * cv2.remap(flow, xy[:, :, 0], xy[:, :, 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    displacement = np.median(delta, axis=1)
    variation = np.median(np.linalg.norm(delta - displacement[:, None], axis=2), axis=1)
    return pos + displacement, variation


def values(objects):
    pos = np.array([(it["x"], it["y"]) for it in objects], "float32").reshape(-1, 2)
    radii = np.array([it["r"] for it in objects], "float32")
    return pos, radii


def link_field(frames):
    centers = [values(f["objects"]) for f in frames]
    tracks = [{"hits": {0: i}, "costs": {}, "pred": p, "r": r} for i, (p, r) in enumerate(zip(*centers[0]))]
    shifts = []
    last = frames[0]["reg"]
    for t in range(1, len(frames)):
        current = frames[t]["reg"]
        if current is None:
            shifts.append(0.0)
            continue
        flow, response = get_flow(last, current)
        backward, _ = get_flow(current, last)
        last = current
        shifts.append(response)
        xy, rad = centers[t]
        active = [tr for tr in tracks if (t - max(tr["hits"])) <= 3]
        if active:
            old = np.stack([tr["pred"] for tr in active])
            r0 = np.array([tr["r"] for tr in active], "float32")
            gaps = np.array([t - max(tr["hits"]) - 1 for tr in active])
            forecast, variation = predict(flow, old, r0)
            for tr, p in zip(active, forecast):
                tr["pred"] = p
            if not len(xy):
                continue
            reverse, var2 = predict(backward, xy, rad)
            rmin = np.minimum(r0[:, None], rad)
            dist = np.linalg.norm(forecast[:, None, :] - xy[None, :, :], axis=2)
            rev_dist = np.linalg.norm(old[:, None, :] - reverse[None, :, :], axis=2)
            ratio = np.abs(np.log(r0[:, None] / rad))
            tolerance = np.minimum(17, 4 + 0.31 * rmin) / (1 + 0.12 * gaps[:, None])
            # Reject links when advancing and reversing cannot locate the same outline.
            mean_dist = 0.56 * dist + 0.44 * rev_dist
            cost = mean_dist / tolerance + 1.45 * ratio + 0.09 * gaps[:, None]
            cost += 0.055 * np.maximum(variation[:, None] + var2[None, :] - 3, 0)
            cost[(dist > 1.28 * tolerance) | (rev_dist > 1.4 * tolerance) | (ratio > 0.43)] = 10
            # Unmatched dummies keep weak associations from blocking clear matches.
            dummy = np.full((len(active), len(active)), 0.90)
            ixx, jxx = linear_sum_assignment(np.concatenate((cost, dummy), axis=1))
            for i, j in zip(ixx, jxx):
                if j >= len(xy) or cost[i, j] > 0.89:
                    continue
                alt_row = np.min(np.delete(cost[i], j), initial=10)
                alt_col = np.min(np.delete(cost[:, j], i), initial=10)
                if min(alt_row, alt_col) - cost[i, j] < 0.11:
                    continue
                tr = active[i]
                tr["hits"][t] = int(j)
                tr["costs"][t] = float(cost[i, j])
                tr["pred"] = xy[j].copy()
                tr["r"] = 0.75 * rad[j] + 0.25 * tr["r"]
    return tracks, shifts


ANG = np.linspace(0, 2 * np.pi, 48, endpoint=False, dtype="float32")
UNIT = np.column_stack((np.cos(ANG), np.sin(ANG)))


def drift_and_flows(frames):
    cumulative = [np.zeros(2)]
    forward = []
    backward = []
    empty_flow = np.zeros((488, 488, 2), dtype="float32")
    for a, b in zip(frames, frames[1:]):
        if a["reg"] is None or b["reg"] is None:
            cumulative.append(cumulative[-1].copy())
            forward.append(empty_flow)
            backward.append(empty_flow)
            continue

        def high_pass(f):
            im = f["reg"].astype("float32")
            return im - cv2.GaussianBlur(im, (0, 0), 8)

        shift, strength = cv2.phaseCorrelate(high_pass(a), high_pass(b), WIN)
        cumulative.append(cumulative[-1] + (2 * np.array(shift) if strength > 0.22 else 0))
        forward.append(get_flow(a["reg"], b["reg"])[0])
        backward.append(get_flow(b["reg"], a["reg"])[0])
    return np.array(cumulative), forward, backward


def stable_hits(track, frames, offsets):
    hits = {}
    for t, i in track["hits"].items():
        obj = frames[t]["objects"][i]
        hits[t] = np.array([obj["x"], obj["y"], obj["r"]])
    if len(hits) < 4:
        return {}
    t = np.array(list(hits))
    values = np.stack(list(hits.values()))
    fixed = values[:, :2] - offsets[t]
    radii = values[:, 2]
    # Most stationary vesicles translate with the field. Reject isolated leaps
    # if the anchors on both sides return to their prior position.
    keep = []
    for n, k in enumerate(t):
        if n == 0:
            keep.append(True)
            continue
        near = np.abs(t - k) <= 4
        near[n] = False
        local = fixed[near]
        ok = not len(local) or np.min(np.linalg.norm(local - fixed[n], axis=1)) < max(8, 0.50 * radii[n])
        keep.append(ok)
    return {k: (values[n], track["hits"][k]) for n, k in enumerate(t) if keep[n]}


def forecasts(hits, offsets, forward, backward):
    t_hit = list(hits)
    xs = np.array([hits[t][0] for t in t_hit])
    shifted = xs[:, :2] - offsets[t_hit]
    for t in range(len(offsets)):
        before = max((j for j in t_hit if j < t), default=None)
        after = min((j for j in t_hit if j > t), default=None)
        distances = [abs(j - t) for j in (before, after) if j is not None]
        closest = min(distances, default=0)
        xs_avg = np.array([np.interp(t, t_hit, shifted[:, i]) for i in (0, 1)]) + offsets[t]
        local = [hits[j][0][2] for j in t_hit if abs(j - t) <= 5]
        r0 = float(np.median(local if local else xs[:, 2]))
        moves = []
        for j in (before, after):
            if j is None or abs(j - t) > 6:
                continue
            pos = hits[j][0][:2][None, :].astype("float32")
            flows = forward if j < t else backward
            steps = range(j, t) if j < t else range(j - 1, t - 1, -1)
            for k in steps:
                pos, _ = predict(flows[k], pos, np.array([r0]))
            moves.append((pos[0], 1 / abs(j - t)))
        if moves:
            xs_avg = 0.42 * xs_avg + 0.58 * np.average(
                [m[0] for m in moves], axis=0, weights=[m[1] for m in moves]
            )
        yield xs_avg, r0, closest


def boundary_score(image, centers, radii):
    x = centers[:, 0, None]
    y = centers[:, 1, None]
    r = radii[:, None]

    def pixels(radius):
        return cv2.remap(
            image,
            (x + radius * UNIT[None, :, 0]).astype("float32"),
            (y + radius * UNIT[None, :, 1]).astype("float32"),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    delta = np.clip(0.22 * r, 1.15, 2.2)
    samples = [pixels(r - 0.6), pixels(r), pixels(r + 0.6)]
    peak = np.maximum.reduce(samples)
    inn, outer = pixels((r - delta).clip(0.5)), pixels(r + delta)
    ridge = np.minimum(peak - inn, peak - outer)
    ridge = gaussian_filter1d(ridge, 0.65, axis=1, mode="wrap")
    coverage = np.mean(ridge >= 5, axis=1)
    sectors = np.sort(np.mean((ridge >= 4).reshape(-1, 6, 8), axis=2), axis=1)
    signal = np.mean(np.clip(ridge, -6, 28), axis=1)
    metric = signal + 15 * coverage + 5 * sectors[:, 1]
    return metric, coverage, sectors[:, 1]


def find_membrane(im, center, radius, gap):
    # Cached membrane image is half the resolution used for contour detection.
    center = (center - 0.5) / 2
    radius = radius / 2
    maxshift = np.clip(0.28 * radius + 1.5, 2.3, 5.3)
    grid = np.linspace(-maxshift, maxshift, 7)
    centers = np.array(
        [(center[0] + x, center[1] + y) for x in grid for y in grid if x * x + y * y <= maxshift**2]
    )
    dr = np.clip(0.20 * radius, 1.15, 3.8)
    rs = np.linspace(max(2.6, radius - dr), radius + dr, 13)
    centers = np.repeat(centers, len(rs), axis=0)
    radii = np.tile(rs, len(centers) // len(rs))
    valid = np.all((centers - radii[:, None] > 1) & (centers + radii[:, None] < 486), axis=1)
    centers, radii = centers[valid], radii[valid]
    if not len(centers):
        return None
    scores, support, sector = boundary_score(im, centers, radii)
    steps = np.linalg.norm(centers - center, axis=1)
    scores -= 4.8 * steps / maxshift + 4.0 * np.abs(radii - radius) / dr
    good = (
        (support >= 0.43 + min(gap, 10) * 0.006) & (sector >= 0.23) & (scores >= 11.5 + min(gap, 10) * 0.11)
    )
    if not good.any():
        return None
    ix = np.argmax(np.where(good, scores, -np.inf))
    xy = centers[ix] * 2 + 0.5
    return dict(
        x=float(xy[0]),
        y=float(xy[1]),
        r=float(2 * radii[ix]),
        source="At647拟合",
        quality=float(scores[ix]),
        support=float(support[ix]),
    )
