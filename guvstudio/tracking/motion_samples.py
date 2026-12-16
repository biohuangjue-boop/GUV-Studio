"""Share measured optical flow at candidate positions, never identities, across fits."""

from typing import NamedTuple

import numpy as np

from guvstudio.core.runtime import completed_jobs
from guvstudio.tracking import assignment as tracking


class Predictions(NamedTuple):
    positions: np.ndarray
    variation: np.ndarray


def _geometry(frame, dtype):
    # Local recovery is attached after association. Keep the same dense leading
    # indices as the full-frame detections, even when a duplicate is suppressed.
    points = []
    for obj in frame["objects"]:
        if "recovery_evidence" in obj:
            break
        points.append((obj["x"], obj["y"], obj["r"]))
    return np.asarray(points, dtype=dtype).reshape(-1, 3)


def _predict(flow, geometry):
    if not len(geometry):
        return Predictions(geometry[:, :2], np.empty(0))
    # OpenCV remap has a 32767-row limit. Do not split the ring of an object.
    parts = [
        tracking.predict(flow, block[:, :2], block[:, 2])
        for block in np.array_split(geometry, 1 + (len(geometry) - 1) // 16000)
    ]
    return Predictions(*(np.concatenate(values) for values in zip(*parts)))


def _pair(first, second, old, new):
    from guvstudio.tracking.open_tracking import _motion

    shift, forward, backward = _motion(first, second)
    if forward is None:
        return shift, None, None
    # Match Identity.observe (float64) and tracking.values (float32) exactly.
    return shift, _predict(forward, old), _predict(backward, new)


def prepare(frames, plan, pool, workers, check, progress=None):
    """Prepare sparse bidirectional predictions once per adjacent readable pair."""
    pairs = []
    previous = -1
    for t, frame in enumerate(frames):
        if frame.get("reg") is None:
            continue
        if previous >= 0:
            pairs.append((previous, t))
        previous = t
    if not pairs:
        return

    def jobs():
        for i, j in pairs:
            before, after = frames[i], frames[j]
            yield (
                (i, j),
                (before["reg"], after["reg"], _geometry(before, float), _geometry(after, np.float32)),
                {},
            )

    results = {}
    for n, (key, value) in enumerate(completed_jobs(pool, max(1, 2 * workers), _pair, jobs(), check), 1):
        results[key] = value
        if progress:
            progress(n, len(pairs), plan["times"][key[1]] + 1)
    plan["_motion_cache"] = results
