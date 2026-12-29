"""Run forward, reference or open-cohort association."""

from collections import defaultdict
from dataclasses import replace

import numpy as np

from guvstudio.core.geometry import SIDE, native_center
from guvstudio.imaging.sources import spatial_scale
from guvstudio.tracking import assignment as tracking
from guvstudio.tracking.enrollment import distance, enrolled_indices


def short_gaps(hits):
    for left, right in zip(hits, hits[1:]):
        if 2 <= right - left <= 3:
            yield from range(left + 1, right)


def selected_tracks(frames, plan, options, cancel):
    start = frames[0]["objects"]
    enrolled, numbers, old_numbers = enrolled_indices(start, options)
    plan["cohort_numbers"] = numbers
    selected = dict(zip(enrolled, numbers))
    plan["seed_membership"] = []
    for index, obj in enumerate(start):
        center = native_center(obj, plan["size"])
        plan["seed_membership"].append(
            dict(
                candidate=index + 1,
                origin=obj.get("proposal_scale", "base"),
                baseline=old_numbers.get(index),
                selected=selected.get(index),
                x=float(center[0]),
                y=float(center[1]),
                diameter=float(obj["d"]),
            )
        )
    if not enrolled:
        return []
    has_membrane = plan["source"].membrane is not None
    method = "膜通道轮廓" if has_membrane else "主通道轮廓"
    if len(frames) == 1:
        return [{0: {**start[i], "source": method}} for i in enrolled]
    linked, _ = tracking.link_field(frames)
    chosen = [
        {t: {**frames[t]["objects"][j], "source": method} for t, j in linked[i]["hits"].items()}
        for i in enrolled
    ]
    if (
        options.fit_membrane
        and (options.multiscale_base or options.candidate_mode) != "edge_circle"
        and has_membrane
        and any(list(short_gaps(list(hits))) for hits in chosen)
    ):
        # Refit only short gaps bracketed by observations of an already enrolled object.
        offsets, forward, backward = tracking.drift_and_flows(frames)
        images = [None if f["reg"] is None else f["reg"].astype("float32") for f in frames]
        scale = spatial_scale(plan["source"]) * plan["size"] / SIDE
        fitted = defaultdict(list)
        for index, hits in zip(enrolled, chosen):
            cancel()
            stable = tracking.stable_hits(linked[index], frames, offsets)
            repair = set(short_gaps(list(stable))) - hits.keys()
            if not repair:
                continue
            for t, (center, r, gap) in enumerate(tracking.forecasts(stable, offsets, forward, backward)):
                if t not in repair or images[t] is None:
                    continue
                obj = tracking.find_membrane(images[t], center, r, gap)
                if obj is None:
                    continue
                x, y = native_center(obj, plan["size"])
                margin = min(x, y, plan["width"] - 1 - x, plan["height"] - 1 - y) * SIDE / plan["size"]
                if margin < obj["r"] or 2 * obj["r"] * scale < options.diameter:
                    continue
                competing = frames[t]["objects"] + fitted[t]
                if any(distance(obj, other) < 0.7 * min(obj["r"], other["r"]) for other in competing):
                    continue
                radius = obj["r"] * scale
                hits[t] = {**obj, "d": 2 * radius, "area": np.pi * radius**2, "source": "膜通道拟合"}
                fitted[t].append(obj)
    return chosen


def fixed_direction(frames, plan, options, cancel, on_sequence, on_tracking_frame=None):
    tracks = selected_tracks(frames, plan, options, cancel)
    initial = [set(tr) for tr in tracks] if options.auto_review else []
    if (
        options.fit_membrane
        and (options.multiscale_base or options.candidate_mode) != "edge_circle"
        and len(frames) > 1
        and tracks
    ):
        from guvstudio.tracking.recovery import recover_tracks

        recover_tracks(frames, tracks, plan, options, cancel)
    from guvstudio.tracking.temporal import complete_tracking

    candidates = complete_tracking(frames, tracks, plan, options, cancel, on_sequence, on_tracking_frame)
    if options.cohort_mode == "reference" and len(frames) > 1 and tracks:
        from guvstudio.tracking.open_tracking import supplement_reference_branch

        before = [set(tr) for tr in tracks]
        supplement_reference_branch(frames, plan, options, tracks, cancel)
        for track, old, reviewable in zip(tracks, before, candidates, strict=True):
            for t in track.keys() - old:
                reviewable[t] = track[t]
    return tracks, initial, candidates


def track_field(frames, plan, options, cancel, on_sequence, on_tracking_frame=None):
    if options.cohort_mode == "all_frames":
        from guvstudio.tracking.open_tracking import open_tracks
        from guvstudio.tracking.ring_gap import enabled as ring_enabled

        drift_tracking = plan.pop("_drift_tracking", False)
        validate_pool = "localRecovery" in plan
        dual_recovery = plan.get("bracketRecoveryEnabled") or ring_enabled(plan, options)
        if (
            validate_pool
            and (plan["localRecovery"]["added"] or dual_recovery)
            and options.tracking_profile != "recommended"
        ):
            # Validate the physical pool under the same independent fit used by
            # smart analysis, regardless of which alternate fit the user opens.
            eligibility_plan = dict(plan)
            if not dual_recovery:
                eligibility_plan.pop("relinkSettings", None)
            open_tracks(
                frames,
                eligibility_plan,
                replace(options, tracking_profile="recommended"),
                cancel,
                primary_recovery=True,
            )
            validate_pool = False
        tracks = open_tracks(
            frames, plan, options, cancel, primary_recovery=validate_pool, on_frame=on_tracking_frame,
            drift_tracking=drift_tracking,
        )
        return tracks, [set(tr) for tr in tracks], tracks
    if options.size_filter:
        options = replace(options, diameter=0.1)
    seed = plan["seed_index"]
    if seed == 0:
        return fixed_direction(frames, plan, options, cancel, on_sequence, on_tracking_frame)

    # Both passes start from the exact same detections and deterministic enrollment.
    # Keep original source frame numbers in image reads and audit evidence.
    def directional(indices):
        branch = {**plan, "times": [plan["times"][k] for k in indices]}
        values = fixed_direction(
            [frames[k] for k in indices], branch, options, cancel, on_sequence, on_tracking_frame
        )
        return branch, values

    after = range(seed, len(frames))
    before = range(seed, -1, -1)
    forward, (ft, fi, fc) = directional(after)
    back, (bt, bi, bc) = directional(before)
    if forward["cohort_numbers"] != back["cohort_numbers"]:
        raise RuntimeError("对照帧两侧的入组编号不一致")
    for name in ("cohort_numbers", "seed_membership"):
        plan[name] = forward[name]

    def merge(right, left):
        return [
            {**{before[j]: v for j, v in l.items() if j}, **{after[j]: v for j, v in r.items()}}
            for r, l in zip(right, left, strict=True)
        ]

    initial = [{after[j] for j in r} | {before[j] for j in l} for r, l in zip(fi, bi, strict=True)]
    return merge(ft, bt), initial, merge(fc, bc)
