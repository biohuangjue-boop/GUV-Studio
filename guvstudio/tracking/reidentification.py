"""Reconnect a missing cohort member using detections on later frames."""

from functools import lru_cache

import cv2
import numpy as np

# Sample at corresponding positions inside two detections. Subtract the
# azimuthal mean at each radius so a circular outline alone cannot identify a GUV.
ANGLES = np.arange(32, dtype=np.float32) * (2 * np.pi / 32)
RADII = np.linspace(0.1, 1.08, 13, dtype=np.float32)[:, None]
DX, DY = RADII * np.cos(ANGLES), RADII * np.sin(ANGLES)
SOURCE = "原编号重识别"


def _signature(image, obj):
    x, y = (obj["x"] - 0.5) / 2, (obj["y"] - 0.5) / 2
    r = obj["r"] / 2
    if r < 4 or min(x, y, image.shape[1] - 1 - x, image.shape[0] - 1 - y) < 1.08 * r:
        return None
    polar = cv2.remap(image, np.float32(x + r * DX), np.float32(y + r * DY), cv2.INTER_LINEAR).astype(
        np.float32
    )
    signal = polar - polar.mean()
    texture = polar - polar.mean(axis=1, keepdims=True)
    whole, detail = np.linalg.norm(signal), np.linalg.norm(texture)
    if whole < 2 * np.sqrt(polar.size) or detail < max(0.13 * whole, 0.9 * np.sqrt(polar.size)):
        return None
    return signal.ravel() / whole, texture.ravel() / detail


def _score(a, b):
    if a is None or b is None:
        return 0.0
    shape = float(a[0] @ b[0])
    texture = float(a[1] @ b[1])
    return 0.45 * shape + 0.55 * texture if shape >= 0.88 and texture >= 0.73 else 0.0


def resume_dormant(frames, tracks, plan, options, cancel):
    """Keep searching to the last frame. Only image detections become observations."""
    if len(frames) < 3 or not tracks:
        return
    # Keep measured anchors fixed during this pass; a run of newly accepted
    # detections must continue to resemble its pre-gap anchor.
    original = [dict(tr) for tr in tracks]
    last = [None] * len(tracks)
    last_location = [None] * len(tracks)
    episode = {}
    times = plan["times"]
    loc = lambda o: np.array([o["x"], o["y"]])

    @lru_cache(maxsize=1024)
    def reference(i, t):
        return _signature(frames[t]["reg"], original[i][t])

    @lru_cache(maxsize=3)
    def candidates(t):
        entries = frames[t]["objects"]
        points = np.array([[o["x"], o["y"]] for o in entries], dtype=float).reshape(-1, 2)
        radii = np.array([o["r"] for o in entries])
        return entries, points, radii

    @lru_cache(maxsize=1024)
    def appearance(t, j):
        return _signature(frames[t]["reg"], frames[t]["objects"][j])

    # A median displacement across common observed IDs compensates for field drift.
    drift = np.zeros((len(frames), 2))
    for t in range(1, len(frames)):
        shifts = [loc(tr[t]) - loc(tr[t - 1]) for tr in original if t in tr and t - 1 in tr]
        drift[t] = drift[t - 1] + (np.median(shifts, axis=0) if len(shifts) >= 3 else 0.0)

    def find(t, ref, i, expected, limit):
        entries, points, radii = candidates(t)
        r = original[i][ref]["r"]
        nearby = np.flatnonzero(
            (np.linalg.norm(points - expected, axis=1) <= limit) & (radii >= 0.84 * r) & (radii <= 1.18 * r)
        )
        matches = sorted(
            ((_score(reference(i, ref), appearance(t, int(j))), int(j)) for j in nearby), reverse=True
        )
        if not matches or matches[0][0] < 0.87:
            return None
        if len(matches) > 1 and matches[1][0] > matches[0][0] - 0.07:
            return None
        score, j = matches[0]
        return j, entries[j], score

    def colocated(a, b):
        return np.hypot(a["x"] - b["x"], a["y"] - b["y"]) < 0.85 * min(a["r"], b["r"])

    for t, frame in enumerate(frames):
        cancel()
        proposed = []
        for i, tr in enumerate(original):
            if t in tr:
                if frame["reg"] is not None:
                    last[i] = t
                    last_location[i] = t
                episode.pop(i, None)
                continue
            ref = last[i]
            if t in tracks[i] or frame["reg"] is None or ref is None or t - ref < 2:
                continue
            position_ref = last_location[i]
            continuing = position_ref == t - 1
            anchor = tr[ref]
            expected = loc(tracks[i][position_ref]) + drift[t] - drift[position_ref]
            limit = max(5.0, (0.45 if continuing else 1.35) * anchor["r"])
            hit = find(t, ref, i, expected, limit)
            if hit is None:
                continue
            j, obj, score = hit
            if any(t in other and colocated(obj, other[t]) for k, other in enumerate(tracks) if i != k):
                continue
            conf = None
            if not continuing:
                if t + 1 >= len(frames) or frames[t + 1]["reg"] is None:
                    continue
                nxt = find(t + 1, ref, i, loc(obj) + drift[t + 1] - drift[t], max(5.0, 0.45 * obj["r"]))
                if nxt is None or _score(appearance(t, j), appearance(t + 1, nxt[0])) < 0.88:
                    continue
                if t + 1 in tracks[i] and not colocated(nxt[1], tracks[i][t + 1]):
                    continue
                if any(
                    t + 1 in other and colocated(nxt[1], other[t + 1])
                    for k, other in enumerate(tracks)
                    if i != k
                ):
                    continue
                conf = nxt[1]
                score = min(score, nxt[2])
            gap = episode[i] if continuing else abs(times[t] - times[position_ref]) - 1
            proposed.append((i, obj, conf, (times[ref] + 1, gap, round(min(1.0, score), 4))))
        # Two dormant IDs claiming the same circle are both ambiguous.
        for i, obj, conf, evidence in proposed:
            if any(
                k != i
                and (
                    colocated(obj, other)
                    or (conf is not None and follow is not None and colocated(conf, follow))
                )
                for k, other, follow, _ in proposed
            ):
                continue
            tracks[i][t] = {**obj, "source": SOURCE, "reacquisition_evidence": evidence}
            last_location[i] = t
            episode[i] = evidence[1]
