"""Reassign an existing, short provisional observation only with two verified anchors."""

from collections import Counter, defaultdict

import cv2
import numpy as np
from scipy.spatial import cKDTree


def _position(obj):
    return np.array([obj["x"], obj["y"]], dtype=float)


def _appearance(image, center, radius):
    # Detector coordinates are on the 976-pixel canvas; registration uses the
    # same padded image at half resolution. Sample equal physical offsets around
    # each measured center, including the rim, even if the middle fit shrank.
    if image is None or radius / 2 < 2.5:
        return None
    side = 1.22 * radius / 2
    x, y = (center - 0.5) / 2
    h, w = image.shape
    if min(x, y) < side + 1 or x + side + 1 >= w or y + side + 1 >= h:
        return None
    steps = np.linspace(-1.22, 1.22, 21, dtype="float32")
    dx, dy = np.meshgrid(steps, steps)
    patch = cv2.remap(
        image.astype("float32", copy=False),
        np.float32(x + dx * radius / 2),
        np.float32(y + dy * radius / 2),
        cv2.INTER_LINEAR,
    )
    samples = patch[dx * dx + dy * dy <= 1.22**2]
    if np.percentile(samples, 95) - np.percentile(samples, 5) < 3.0:
        return None
    samples = samples - samples.mean()
    norm = np.linalg.norm(samples)
    return samples / norm if norm > 0.0 else None


def _frame_index(tracks, relevant):
    observations = defaultdict(list)
    for tr in tracks:
        for t in relevant.intersection(tr.hits):
            observations[t].append((tr.number, tr.hits[t]))
    indices = {}
    for t, row in observations.items():
        centers = np.array([_position(obj) for _, obj in row])
        radii = np.array([obj["r"] for _, obj in row])
        indices[t] = (cKDTree(centers), centers, radii, [number for number, _ in row], max(radii))
    return indices


def _evidence(frames, times, drifts, indices, t, owner, temporary):
    if abs(times[t] - times[t - 1]) != 1 or times[t + 1] - times[t] != times[t] - times[t - 1]:
        return "nonconsecutive_source", {}
    objects = [owner.hits[t - 1], temporary.hits[t], owner.hits[t + 1]]
    centers = np.array([_position(obj) for obj in objects])
    radii = np.array([obj["r"] for obj in objects], dtype=float)
    if not np.isfinite(radii).all() or min(radii) <= 0:
        return "size_disagreement", {}
    anchor_ratio = min(radii[0], radii[2]) / max(radii[0], radii[2])
    radius = float(np.sqrt(radii[0] * radii[2]))
    middle_ratio = radii[1] / radius
    if anchor_ratio < 0.84 or not 0.67 <= middle_ratio <= 1.42:
        return "size_disagreement", {}
    corrected = centers - np.asarray(drifts[t - 1 : t + 2])
    residual = np.linalg.norm(corrected[1] - 0.5 * (corrected[0] + corrected[2]))
    max_step = max(np.linalg.norm(np.diff(corrected, axis=0), axis=1))
    if residual > max(0.85, 0.20 * radius) or max_step > max(1.5, 0.40 * radius):
        return "motion_disagreement", {}

    for u, center, identity in zip(range(t - 1, t + 2), centers, (owner, temporary, owner)):
        tree, points, sizes, numbers, largest = indices[u]
        near = tree.query_ball_point(center, max(3.0, 0.90 * (radius + largest)))
        for j in near:
            if numbers[j] != identity.number and np.linalg.norm(center - points[j]) <= max(
                3.0, 0.90 * (radius + sizes[j])
            ):
                return "competing_neighbor", {}

    patches = [
        _appearance(frames[u].get("reg"), center, radius) for u, center in zip(range(t - 1, t + 2), centers)
    ]
    if any(p is None for p in patches):
        return "insufficient_image", {}
    correlations = [float(np.clip(patches[i] @ patches[j], -1.0, 1.0)) for i, j in ((0, 1), (1, 2), (0, 2))]
    if min(correlations) < 0.82:
        return "appearance_disagreement", {}
    return None, dict(
        centerResidualWorkingPx=float(residual),
        maxStepWorkingPx=float(max_step),
        middleToAnchorRadiusRatio=float(middle_ratio),
        anchorRadiusRatio=float(anchor_ratio),
        nccLeft=correlations[0],
        nccRight=correlations[1],
        nccAnchors=correlations[2],
    )


def reconcile_bridges(frames, plan, tracks, drifts, channel, cancel):
    """Apply a one-frame sandwich to existing observations. Leave competing claims unresolved."""
    events = plan["open_events"]
    counts = plan["open_frame_counts"]
    times = plan["times"]
    audit = dict(
        enabled=True,
        algorithm="bidirectional_single_frame_v1",
        considered=0,
        accepted=0,
        rejectedReasons={},
        bridges=[],
    )
    plan["smart_tracking"] = audit
    for count in counts:
        count["smartBridged"] = 0
    by_number = {tr.number: tr for tr in tracks}
    reasons = Counter()
    proposals = defaultdict(list)
    for tr in tracks:
        if not tr.tentative:
            continue
        audit["considered"] += 1
        if len(tr.hits) != 1 or len(tr.possible) != 1:
            reasons["nonunique_or_multiframe"] += 1
            continue
        t = next(iter(tr.hits))
        owner = by_number.get(next(iter(tr.possible)))
        if (
            owner is None
            or owner.tentative
            or t in owner.hits
            or t - 1 not in owner.hits
            or t + 1 not in owner.hits
            or owner.hits[t + 1].get("open_status") != "reappear"
        ):
            reasons["no_two_sided_anchors"] += 1
            continue
        proposals[t, owner.number].append(tr)
    relevant = {u for t, _ in proposals for u in (t - 1, t, t + 1)}
    indices = _frame_index(tracks, relevant) if relevant else {}
    # A longer or multiply ambiguous provisional track may also claim this
    # owner. It cannot be repaired here, but its competing claim still vetoes
    # the singleton even if the two detections have separated geometrically.
    competitors = defaultdict(set)
    if proposals:
        for tr in tracks:
            if tr.tentative:
                for t, obj in tr.hits.items():
                    for number in obj.get("open_possible_numbers", tr.possible):
                        if (t, number) in proposals:
                            competitors[t, number].add(tr.number)
    # Decide from the original tracks. A previous recovery cannot furnish an anchor.
    accepted = []
    for (t, number), claims in proposals.items():
        cancel()
        if len(claims) > 1 or len(competitors[t, number]) > 1:
            reasons["competing_claim"] += len(claims)
            continue
        owner, temporary = by_number[number], claims[0]
        reason, evidence = _evidence(frames, times, drifts, indices, t, owner, temporary)
        if reason:
            reasons[reason] += 1
            continue
        accepted.append((t, owner, temporary, evidence))
    audit["rejectedReasons"] = dict(reasons)
    audit["accepted"] = len(accepted)
    if not accepted:
        return tracks
    # Events retain original candidate indexes and coordinates. Reappearance
    # events bordering a resolved interruption become continuous observations.
    indexed = defaultdict(list)
    for event in events:
        indexed[event["t"], event["number"]].append(event)
    retired = set()
    from guvstudio.core.geometry import SIDE

    for t, owner, temporary, evidence in accepted:
        record = dict(
            sourceFrame=times[t] + 1,
            previousFrame=times[t - 1] + 1,
            nextFrame=times[t + 1] + 1,
            originalNumber=temporary.number,
            restoredNumber=owner.number,
            **evidence,
        )
        record["centerResidualNativePx"] = evidence["centerResidualWorkingPx"] * plan["size"] / SIDE
        audit["bridges"].append(record)
        restored = {
            **temporary.hits[t],
            "source": channel + "逐帧实测 · 前后三帧核对回连",
            "open_status": "smart_bridge",
            "original_open_number": temporary.number,
        }
        owner.hits[t] = restored
        owner.hits[t + 1] = {
            **owner.hits[t + 1],
            "source": channel + "逐帧实测 · 连续实测",
            "open_status": "linked",
        }
        for event in indexed[t, temporary.number]:
            event.update(originalNumber=temporary.number, number=owner.number)
            if event["event"] == "ambiguous":
                event.update(event="smart_bridge", originalEvent="ambiguous", bridgeEvidence=record)
        for event in indexed[t + 1, owner.number]:
            if event["event"] == "reappear":
                event.update(
                    event="smart_continuity", originalEvent="reappear", originalGap=event["gap"], gap=0
                )
        counts[t]["smartBridged"] += 1
        counts[t]["provisional"] -= 1
        counts[t + 1]["reappeared"] -= 1
        retired.add(temporary.number)
    return [tr for tr in tracks if tr.number not in retired]
