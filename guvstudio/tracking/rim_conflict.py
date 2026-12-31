"""Check for a switch between two superposed, independently visible rims.

A sudden change in size or position is allowed. It only prompts a second look.
If two distinct contours coexist on the *same* exposure, flag that observation
for clear-single screening. Never edit the ID or average the sizes over time.
"""

import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.tracking.arc_evidence import fit


def _observed(o):
    return o is not None and o.get("open_status") != "ambiguous" and not o.get("freeOutline")


def mark_seeds(tracks, plan, cancel):
    """Pass native coordinates only. Keep identity history out of the detector cache."""
    times = plan["times"]
    scale = plan["size"] / SIDE
    if len(times) < 2:
        return
    steps = [[] for _ in times]
    for tr in tracks:
        cancel()
        for t, obj in tr.items():
            prev = tr.get(t - 1)
            if not (_observed(obj) and _observed(prev)) or times[t] - times[t - 1] != 1:
                continue
            if min(obj["r"], prev["r"]) >= 0.90 * max(obj["r"], prev["r"]):
                steps[t].append((obj["x"] - prev["x"], obj["y"] - prev["y"]))
    drift = np.cumsum([np.median(v, axis=0) if len(v) >= 5 else np.zeros(2) for v in steps], axis=0)
    for tr in tracks:
        cancel()
        for t, current in tr.items():
            if not _observed(current) or current["r"] * scale < 12:
                continue
            hints = []
            for direction in (-1, 1):
                for lag in (1, 2, 3):
                    q = t + lag * direction
                    alt = tr.get(q)
                    if not _observed(alt) or abs(times[t] - times[q]) != lag:
                        break
                    if "recovery_evidence" in alt:
                        continue
                    small = min(alt["r"], current["r"])
                    ratio = small / max(alt["r"], current["r"])
                    if small * scale < 12 or not 0.58 <= ratio <= 0.89:
                        continue
                    point = np.array([alt["x"], alt["y"]]) + drift[t] - drift[q]
                    dist = np.linalg.norm(point - (current["x"], current["y"]))
                    if 0.10 * small <= dist <= 0.70 * small:
                        hints.append((tuple((point + 0.5) * scale - 0.5), alt["r"] * scale, times[q] + 1))
                        break
            if hints:
                # Copy so no later fit, candidate catalog or source row inherits the hint.
                tr[t] = dict(current, _rimHints=hints)


def verify(raw, point, hints):
    """The hint alone cannot disqualify an observation, even on a large size change."""
    x, y, r = point
    first = fit(raw, np.array([x, y]), r)
    if first is None or not first.supported():
        return None
    for xy, radius, frame in hints:
        second = fit(raw, np.asarray(xy), radius)
        if second is None or not second.supported():
            continue
        small, large = sorted((first.radius, second.radius))
        offset = float(np.linalg.norm(first.center - second.center))
        # Ignore concentric membrane flanks, jitter and different initializations
        # which converge to one boundary. Two spatially distinct arcs must remain.
        if not (small <= 0.89 * large and max(3.0, 0.14 * small) < offset <= 0.73 * small):
            continue
        if offset + large - small < 0.30 * large:
            continue
        return dict(
            probeFrame=int(frame),
            primary=[round(float(a), 3) for a in (*first.center, first.radius)],
            alternate=[round(float(a), 3) for a in (*second.center, second.radius)],
            primarySupport=round(first.coverage, 4),
            alternateSupport=round(second.coverage, 4),
        )
    return None
