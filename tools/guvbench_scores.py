"""Identity-blind spatial matching followed by trajectory scoring on synthetic data.

The IDF1 here is conditional on the fixed spatial assignments. It does not use
identities to resolve spatial ties. All counts refer to one independent field.
"""

from collections import Counter, defaultdict
from numbers import Integral

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import cdist


def _match(truth, pred):
    if not truth or not pred:
        return []
    gt = np.asarray([obj[1:] for obj in truth], dtype=float)
    detections = np.asarray([obj[1:] for obj in pred], dtype=float)
    distance = cdist(gt[:, :2], detections[:, :2])
    radius = gt[:, 2, None]
    observed = detections[None, :, 2]
    allowed = (distance <= 0.6 * radius) & (observed >= 0.5 * radius) & (observed <= 2 * radius)
    if not allowed.any():
        return []
    # Every extra forbidden edge costs more than the sum of all valid distances.
    # This maximizes cardinality, then minimizes total center distance in pixels.
    penalty = (min(distance.shape) + 1) * max(1.0, distance[allowed].max())
    rows, cols = linear_sum_assignment(np.where(allowed, distance, penalty))
    return [(int(i), int(j)) for i, j in zip(rows, cols, strict=True) if allowed[i, j]]


def _validate(objects, *, reference):
    seen = set()
    for key, x, y, r in objects:
        if not isinstance(key, Integral) or key == 0 or (reference and key < 0):
            raise ValueError("Expected positive truth IDs and nonzero signed prediction IDs")
        if key > 0 and key in seen:
            raise ValueError("Duplicate definite track ID within a frame")
        seen.add(key)
        if reference and (not np.isfinite([x, y, r]).all() or r <= 0):
            raise ValueError("Truth must have finite coordinates and a positive radius")


def score(truth, pred):
    """Compare sequences of (ID, center x, center y, equivalent radius) frames.

    Only visible true objects are supplied. Negative predictions count toward
    detection but cannot earn identity credit. Transitions bridge missing and
    uncertain observations. IDF1 is a fraction, zero for two empty sequences.
    """
    matches = []
    detected = pending = matched = links = wrong_links = switches = 0
    visible = Counter()
    last_pred, last_truth = {}, {}
    cooccurrence = defaultdict(Counter)
    owners = defaultdict(set)
    for reference, predictions in zip(truth, pred, strict=True):
        _validate(reference, reference=True)
        _validate(predictions, reference=False)
        visible.update(obj[0] for obj in reference)
        detected += len(predictions)
        pending += sum(1 for obj in predictions if obj[0] < 0)
        pairs = _match(reference, predictions)
        matches.append(pairs)
        matched += len(pairs)
        for i, j in pairs:
            actual, assigned = int(reference[i][0]), int(predictions[j][0])
            if assigned < 0:
                continue
            cooccurrence[actual][assigned] += 1
            owners[assigned].add(actual)
            if actual in last_pred:
                switches += last_pred[actual] != assigned
            if assigned in last_truth:
                links += 1
                wrong_links += last_truth[assigned] != actual
            last_pred[actual] = assigned
            last_truth[assigned] = actual

    # A global bijection up to unassigned tracks makes arbitrary ID names immaterial.
    idtp = consistent = 0
    if cooccurrence:
        columns = {key: j for j, key in enumerate(owners)}
        shared = np.zeros((len(cooccurrence), len(columns)), dtype=np.int64)
        for i, (actual, counts) in enumerate(cooccurrence.items()):
            for assigned, count in counts.items():
                shared[i, columns[assigned]] = count
                if count == visible[actual] and len(owners[assigned]) == 1:
                    consistent += 1
        rows, cols = linear_sum_assignment(shared, maximize=True)
        idtp = int(shared[rows, cols].sum())
    gt = sum(visible.values())
    return dict(
        gt=gt,
        detected=detected,
        matched=matched,
        fp=detected - matched,
        fn=gt - matched,
        pending=pending,
        idtp=idtp,
        idfp=detected - idtp,
        idfn=gt - idtp,
        idf1=2 * idtp / (gt + detected) if gt + detected else 0.0,
        switches=switches,
        wrong_links=wrong_links,
        links=links,
        consistent=consistent,
        tracks=len(visible),
        matches=matches,
    )
