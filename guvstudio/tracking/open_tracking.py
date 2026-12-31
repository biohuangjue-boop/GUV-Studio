"""Open-cohort identities from measured detections with conservative gap association."""

from collections import defaultdict
from dataclasses import dataclass, field, replace

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.tracking import assignment as tracking
from guvstudio.tracking.motion_samples import Predictions
from guvstudio.tracking.tracking_profiles import (
    PARAMETERS,
    local_image_matches,
    merged_observations,
    recommend_profile,
)


@dataclass
class Identity:
    number: int
    tentative: bool = False
    possible: set = field(default_factory=set)
    hits: dict = field(default_factory=dict)
    last: int = -1
    pos: np.ndarray | None = None
    radius: float = 0.0
    drift: np.ndarray | None = None
    velocity: np.ndarray = field(default_factory=lambda: np.zeros(2))
    log_growth: float = 0.0

    def observe(self, t, obj, drift, status, possible, channel):
        xy = np.array([obj["x"], obj["y"]], dtype=float)
        r = float(obj["r"])
        if self.last >= 0:
            gap = t - self.last
            displacement = (xy - self.pos - (drift - self.drift)) / gap
            self.velocity = 0.7 * displacement + 0.3 * self.velocity if gap <= 3 else np.zeros(2)
            self.log_growth = float(np.clip(np.log(r / self.radius) / gap, -0.16, 0.16)) if gap <= 3 else 0.0
        self.last, self.pos, self.radius, self.drift = t, xy, r, drift.copy()
        text = {
            "first": "起始帧实测",
            "new": "首次出现",
            "linked": "连续实测",
            "reappear": "缺测后重现",
            "ambiguous": "身份待定",
        }[status]
        self.hits[t] = {**obj, "source": channel + "逐帧实测 · " + text, "open_status": status}
        if possible:
            self.hits[t]["open_possible_numbers"] = sorted(possible)
            self.possible.update(possible)


def _distinct(objects):
    """Collapse only near-coincident centers. Keep the order of the original detector."""
    xy, r = tracking.values(objects)
    kept = []
    duplicate = {}
    if not len(xy):
        return kept, duplicate
    # Old candidates precede additional scales. A cell-sized search avoids
    # quadratic comparisons on densely populated fields.
    tree = cKDTree(xy)
    accepted = set()
    nearby = tree.query_ball_point(xy, np.maximum(0.65, 0.24 * r.astype(float)), return_sorted=False)
    for j, (point, radius) in enumerate(zip(xy, r)):
        prior = nearby[j]
        copies = []
        for i in prior:
            if i not in accepted:
                continue
            distance = float(np.linalg.norm(xy[i] - point))
            small, big = sorted((float(r[i]), float(radius)))
            if distance <= 0.65 or (small > 0.65 * big and distance < 0.24 * small):
                copies.append((distance, i))
        if copies:
            duplicate[j] = min(copies)[1]
        else:
            kept.append(j)
            accepted.add(j)
    return kept, duplicate


def _motion(previous, current):
    if previous is None or current is None or not np.any(previous) or not np.any(current):
        return np.zeros(2), None, None

    def highpass(image):
        f = image.astype("float32")
        return f - cv2.GaussianBlur(f, (0, 0), 8)

    shift, strength = cv2.phaseCorrelate(highpass(previous), highpass(current), tracking.WIN)
    drift = 2 * np.asarray(shift) if strength > 0.22 and np.linalg.norm(shift) <= 55 else np.zeros(2)
    return drift, tracking.get_flow(previous, current)[0], tracking.get_flow(current, previous)[0]


def _crossing_conflicts(links, objects, t, drift):
    """Keep comparable, intersecting recent trajectories provisional at a crossing."""
    current = [(col, tr) for col, tr in links.items() if tr.last == t - 1]
    if len(current) < 2:
        return {}
    centers = np.array([[objects[col]["x"], objects[col]["y"]] for col, _ in current])
    old = np.array([tr.pos + drift - tr.drift for _, tr in current])
    velocity = np.array([tr.velocity for _, tr in current])
    radii = np.array([tr.radius for _, tr in current])
    tree = cKDTree(old)
    conflicts = defaultdict(set)
    for i, neighbors in enumerate(tree.query_ball_point(old, 3.1 * radii + 1.0)):
        for j in neighbors:
            if j == i or radii[j] > radii[i] or (radii[j] == radii[i] and j < i):
                continue
            small, large = sorted((radii[i], radii[j]))
            if small < 0.66 * large:
                continue
            before = old[i] - old[j]
            after = centers[i] - centers[j]
            if np.linalg.norm(after) > 2.8 * large + 1.0:
                continue
            # An actual order reversal or two opposing velocities pointing into
            # the same core leave identity uncertain, even with a mutual nearest
            # neighbor. Parallel motion of adjacent spheres is not a crossing.
            predicted = before + velocity[i] - velocity[j]
            for end in (after, predicted):
                step = end - before
                sq = float(step @ step)
                if sq <= 1e-6 or before @ end > 0:
                    continue
                closest = before + np.clip(-(before @ step) / sq, 0, 1) * step
                if np.linalg.norm(closest) < max(1.0, 0.58 * small):
                    a, b = current[i], current[j]
                    conflicts[a[0]].update((a[1].number, b[1].number))
                    conflicts[b[0]].update((a[1].number, b[1].number))
                    break
    return conflicts


def _links(identities, objects, columns, t, drift, last_image, forward, backward, profile="legacy"):
    """One-to-one mutual matches with a margin against both competing identities and objects."""
    if not identities or not columns:
        return {}, {}
    cfg = PARAMETERS[profile]
    local = [objects[j] for j in columns]
    xy, radii = tracking.values(local)
    search = cKDTree(xy)
    old = np.array([tr.pos for tr in identities])
    radius = np.array([tr.radius for tr in identities])
    gaps = np.array([t - tr.last for tr in identities])
    site = old + drift - np.array([tr.drift for tr in identities])
    travel = np.array([tr.velocity for tr in identities]) * np.minimum(gaps, 2)[:, None]
    speed = np.linalg.norm(travel, axis=1)
    travel_limit = 0.42 * radius + 2.0
    if profile != "legacy":
        travel_limit *= np.minimum(gaps, 2)
    travel *= np.minimum(1.0, travel_limit / np.maximum(speed, 1e-9))[:, None]
    travel[gaps > 3] = 0
    forecast = site + travel
    use_flow = np.zeros(len(identities), dtype=bool)
    reverse = None
    if forward is not None:
        indices = np.flatnonzero(np.array([tr.last for tr in identities]) == last_image)
        if len(indices):
            if isinstance(forward, Predictions):
                # Rows always refer to the detected pool before any identity decisions.
                src = [identities[i].hits[last_image]["_review_index"] for i in indices]
                prediction, variation = forward.positions[src], forward.variation[src]
                reverse = backward.positions[columns]
            else:
                prediction, variation = tracking.predict(forward, old[indices], radius[indices])
                reverse, _ = tracking.predict(backward, xy, radii)
            reliable = (variation < 0.28 * radius[indices] + 2.5) & (
                np.linalg.norm(prediction - site[indices], axis=1) < 0.80 * radius[indices] + 8.0
            )
            good = indices[reliable]
            forecast[good] = 0.83 * prediction[reliable] + 0.17 * forecast[good]
            use_flow[good] = True
    gate = np.clip(3.5 + 0.43 * radius, 5.0, 28.0) * (1 + 0.11 * np.minimum(gaps - 1, 3))
    # After a long absence, widen neither the radius band nor the spatial gate indefinitely.
    gate[gaps > 6] = np.clip(2.0 + 0.32 * radius[gaps > 6], 3.8, 18.0)
    baseline_gate = gate
    if profile != "legacy":
        gate = gate * np.where(gaps > 6, cfg.long_gap_search_scale, cfg.search_scale)
    growth = np.array([tr.log_growth for tr in identities])
    expected = radius * np.exp(growth * np.minimum(gaps, 2) * (gaps <= 4))
    # Tightening a preset must not hide a plausible rival and artificially
    # make a match unique. New presets keep a broader veto-only neighborhood.
    query_gate = gate if profile == "legacy" else np.maximum(gate, baseline_gate)
    neighborhoods = search.query_ball_point(forecast, query_gate * 1.35)
    rows = defaultdict(list)
    cols = defaultdict(list)
    admissible = set()
    # Score only spatial neighbours. Vectorising these sparse pairs avoids a
    # separate series of NumPy allocations per candidate and per alternate fit.
    ii = np.repeat(np.arange(len(neighborhoods)), [len(row) for row in neighborhoods])
    if not len(ii):
        return {}, {}
    jj = np.fromiter((j for near in neighborhoods for j in near), dtype=np.intp, count=len(ii))
    distance = np.linalg.norm(xy[jj] - forecast[ii], axis=1)
    mismatch = np.minimum(abs(np.log(radii[jj] / expected[ii])), abs(np.log(radii[jj] / radius[ii])) + 0.06)
    cost = distance / gate[ii] + cfg.radius_cost * mismatch
    active = use_flow[ii]
    if active.any():
        rev = np.linalg.norm(reverse[jj[active]] - old[ii[active]], axis=1)
        cost[active] = 0.78 * cost[active] + 0.22 * (
            rev / gate[ii[active]] + cfg.radius_cost * mismatch[active]
        )
    short = gaps[ii] <= 4
    radius_gate = np.where(short, cfg.log_radius_gate, cfg.long_gap_log_radius_gate)
    valid = (distance < 1.18 * gate[ii]) & (mismatch < radius_gate) & (cost < 1.14)
    possible = valid
    if profile != "legacy":
        admissible.update((i, columns[j]) for i, j in zip(ii[valid].tolist(), jj[valid].tolist()))
        veto_radius = np.maximum(radius_gate, np.where(short, 0.52, 0.35)) + 0.045
        possible = valid | ((distance < 1.18 * query_gate[ii]) & (mismatch < veto_radius) & (cost < 1.37))
    for i, j, score in zip(ii[possible].tolist(), jj[possible].tolist(), cost[possible].tolist()):
        col = columns[j]
        rows[i].append((score, col))
        cols[col].append((score, i))
    for row in rows.values():
        row.sort()
    for col in cols.values():
        col.sort()
    definite = {}
    for i, row in rows.items():
        score, col = row[0]
        competing = cols[col]
        if competing[0][1] != i:
            continue
        gap = int(gaps[i])
        limit = cfg.adjacent_score if gap == 1 else (cfg.short_gap_score if gap <= 6 else cfg.long_gap_score)
        margin = cfg.short_margin if gap <= 3 else cfg.long_margin
        alternative = min(
            row[1][0] if len(row) > 1 else np.inf, competing[1][0] if len(competing) > 1 else np.inf
        )
        if (
            score <= limit
            and alternative - score >= margin
            and (profile == "legacy" or (i, col) in admissible)
        ):
            definite[col] = identities[i]
    crossings = _crossing_conflicts(definite, objects, t, drift) if cfg.crossing_veto else {}
    for col in crossings:
        definite.pop(col)
    # Once a clear match accounts for an old object, a second simultaneous,
    # spatially distinct observation cannot be the same old object.
    used = {tr.number for tr in definite.values()}
    residual = {
        col: {identities[i].number for _, i in values if identities[i].number not in used}
        for col, values in cols.items()
        if col not in definite
    }
    for col, numbers in crossings.items():
        residual[col].update(numbers)
    return definite, residual


def open_tracks(frames, plan, options, cancel, *, primary_recovery=False, on_frame=None, drift_tracking=False):
    """Return measured tracks. Time indices in metadata are zero-based; sourceFrame is one-based."""
    from guvstudio.core.geometry import native_center
    from guvstudio.tracking.enrollment import enrolled_indices

    original_frames = frames
    if "bracketed" in plan.get("localRecovery", {}) or "ringGap" in plan.get("localRecovery", {}):
        # A prior recommended fit already finalized this physical pool.
        primary_recovery = False
    local_rows = [[(j, o) for j, o in enumerate(fr["objects"]) if "recovery_evidence" in o] for fr in frames]
    bracket_rows = None
    if any(local_rows):
        # New observations are appended after global candidates. Associate the latter
        # first so a rescue cannot displace any existing identity or mint a new one.
        frames = [
            dict(fr, objects=fr["objects"][: rows[0][0]]) if rows else fr
            for fr, rows in zip(frames, local_rows, strict=True)
        ]
        if any("rightAnchorFrame" in o["recovery_evidence"] for row in local_rows for _, o in row):
            primary_recovery = False
            bracket_rows = [
                [(j, o) for j, o in rows if "rightAnchorFrame" in o["recovery_evidence"]]
                for rows in local_rows
            ]
            local_rows = [
                [(j, o) for j, o in rows if "rightAnchorFrame" not in o["recovery_evidence"]]
                for rows in local_rows
            ]
    fixed_seed = "trackingStartFrame" in plan
    tracks = []
    events = []
    frames_info = []
    membership = []
    plan["open_events"] = events
    plan["open_frame_counts"] = frames_info
    plan["seed_membership"] = membership
    counter = 1
    drift = np.zeros(2)
    requested = getattr(options, "tracking_profile", "legacy")
    smart = getattr(options, "smart_analysis", False)
    profile_report = recommend_profile(
        frames, plan, requested, cancel, evaluate=smart or requested != "legacy"
    )
    plan["tracking_profile_report"] = profile_report
    profile = profile_report["selected"]
    profile_report.update(localImageMatches=0, mergedObservationsWithheld=0)
    use_bridge = bool(getattr(options, "smart_bridge", True)) and (smart or requested != "legacy")
    profile_report["bridgeEnabled"] = use_bridge
    smart_drifts = [] if use_bridge or "relinkSettings" in plan else None
    previous = None
    previous_observations = []
    last_image = -1
    channel = "膜通道" if plan["source"].membrane is not None else "主通道"
    locator_info = plan.get("smartLocator")
    if locator_info and plan["source"].membrane is None and locator_info["selected"] != plan["source"].egfp:
        channel = f"定位通道 {locator_info['name']}"
    for t, frame in enumerate(frames):
        cancel()
        objects = frame["objects"]
        kept, duplicates = _distinct(objects)
        raw_frame = plan["times"][t] + 1

        def event(j, number, status, possible=(), gap=0):
            obj = objects[j]
            x, y = native_center(obj, plan["size"])
            events.append(
                dict(
                    t=t,
                    sourceFrame=raw_frame,
                    number=number,
                    event=status,
                    candidate=j + 1,
                    x=float(x),
                    y=float(y),
                    diameter=float(obj["d"]),
                    possibleNumbers=sorted(possible),
                    gap=gap,
                )
            )

        seed_numbers = {}
        if t == 0:
            indices, numbers, baseline = enrolled_indices(objects, replace(options, enroll_all=True))
            seed_numbers = dict(zip(indices, numbers))
            counter = max(numbers, default=0) + 1
            for j, obj in enumerate(objects):
                x, y = native_center(obj, plan["size"])
                membership.append(
                    dict(
                        candidate=j + 1,
                        origin=obj.get("proposal_scale", "base"),
                        baseline=baseline.get(j),
                        selected=None if j in duplicates else seed_numbers[j],
                        duplicateOf=seed_numbers[duplicates[j]] if j in duplicates else None,
                        x=float(x),
                        y=float(y),
                        diameter=float(obj["d"]),
                    )
                )
        image = frame.get("reg")
        # Only images are shared across alternate fits. Matches and IDs are recomputed.
        cache = plan.get("_motion_cache")
        key = (last_image, t)
        if cache is not None and key in cache:
            increment, forward, backward = cache[key]
        else:
            increment, forward, backward = _motion(previous, image)
            # Two 488 x 488 x 2 float32 maps per pair, at most 128 MiB in one field.
            if cache is not None and len(cache) < 35 and forward is not None:
                cache[key] = (increment, forward, backward)
        drift += increment
        if smart_drifts is not None:
            smart_drifts.append(drift.copy())
        confirmed = [tr for tr in tracks if not tr.tentative]
        matched, ambiguous = _links(
            confirmed, objects, kept, t, drift, last_image, forward, backward, profile
        )
        alternate = {}
        is_adjacent = t > 0 and abs(plan["times"][t] - plan["times"][t - 1]) == 1
        if profile != "legacy" and is_adjacent:
            merges = merged_observations(previous_observations, objects, kept, increment)
            for col, claims in merges.items():
                matched.pop(col, None)
                ambiguous.setdefault(col, set()).update(claims)
            profile_report["mergedObservationsWithheld"] += len(merges)
            if profile == "adaptive":
                adjacent = [tr for tr in confirmed if tr.last == t - 1]
                alternate = local_image_matches(
                    adjacent, frames, t, objects, kept, increment, matched, ambiguous
                )
                matched.update(alternate)
                for col in alternate:
                    ambiguous.pop(col, None)
                profile_report["localImageMatches"] += len(alternate)
        # Tentative observations remain countable. Continue a short provisional
        # segment only when it too is unique, giving reliable earlier IDs first claim.
        remaining = [j for j in kept if j not in matched]
        recent = [tr for tr in tracks if tr.tentative and t - tr.last <= 3]
        provisional, _ = _links(recent, objects, remaining, t, drift, last_image, forward, backward, profile)
        frame_ids = {}
        previous_observations = []
        counts = dict(
            t=t,
            sourceFrame=raw_frame,
            candidates=len(objects),
            observed=len(kept),
            new=0,
            reappeared=0,
            provisional=0,
            duplicates=len(duplicates),
        )
        for j in kept:
            possible = ambiguous.get(j, set())
            tr = matched.get(j) or provisional.get(j)
            gap = 0
            if tr is None:
                if fixed_seed and t > 0:
                    continue
                number = seed_numbers[j] if t == 0 else counter
                if t > 0:
                    counter += 1
                tr = Identity(number, bool(possible))
                tracks.append(tr)
                status = "ambiguous" if possible else ("first" if t == 0 else "new")
            elif tr.tentative:
                possible = possible | tr.possible
                status = "ambiguous"
            else:
                gap = t - tr.last - 1
                status = "reappear" if gap else "linked"
            tr.observe(t, objects[j], drift, status, possible, channel)
            if j in alternate:
                tr.hits[t]["association_evidence"] = "local_image"
                tr.hits[t]["source"] += " · 局部双向原图核对"
            frame_ids[j] = tr.number
            if profile != "legacy":
                owners = set(tr.possible) if tr.tentative else {tr.number}
                previous_observations.append((tr.pos, tr.radius, owners))
            if status != "linked":
                event(j, tr.number, status, possible, gap)
            counts["new"] += int(status in ("first", "new"))
            counts["reappeared"] += int(status == "reappear")
            counts["provisional"] += int(tr.tentative)
        if fixed_seed:
            counts["observed"] = len(frame_ids)
            # Unassigned neighbours can still overlap the rim of an enrolled GUV.
            original_frames[t]["outsideCohort"] = [objects[j] for j in kept if j not in frame_ids]
        for j, representative in duplicates.items():
            if representative in frame_ids:
                event(j, frame_ids[representative], "duplicate")
        frames_info.append(counts)
        if image is not None:
            previous = image
            last_image = t
        if on_frame:
            on_frame("逐帧关联", t + 1, len(frames), raw_frame)
    if use_bridge:
        if on_frame:
            on_frame("核对双侧证据", 0, 0, None)
        from guvstudio.tracking.smart_tracking import reconcile_bridges

        tracks = reconcile_bridges(frames, plan, tracks, smart_drifts, channel, cancel)
    elif smart or requested != "legacy":
        plan["smart_tracking"] = dict(
            enabled=False,
            algorithm="bidirectional_single_frame_v1",
            considered=0,
            accepted=0,
            rejectedReasons={},
            bridges=[],
        )
        for row in frames_info:
            row["smartBridged"] = 0
    if any(local_rows):
        from guvstudio.tracking.open_recovery import attach_observations

        attach_observations(
            local_rows,
            tracks,
            plan,
            channel,
            cancel,
            primary_frames=original_frames if primary_recovery else None,
        )
    elif "localRecovery" in plan:
        for row in frames_info:
            row["localRecovered"] = 0
    if "relinkSettings" in plan:
        if on_frame:
            on_frame("核对断轨接回", 0, 0, None)
        from guvstudio.tracking.track_relink import reconcile

        plan["candidateMode"] = getattr(options, "candidate_mode", None)
        tracks = reconcile(frames, plan, tracks, smart_drifts, channel, cancel)
    # Add new measurements after identity assignment. Recovered rows cannot feed
    # the assignment or become an endpoint that validates another measurement.
    if plan.get("bracketRecoveryEnabled") and primary_recovery:
        from guvstudio.tracking.bracket_recovery import add_bracketed

        add_bracketed(original_frames, plan, tracks, channel, cancel, plan.get("bracketProgress"))
    elif bracket_rows is not None and any(bracket_rows):
        from guvstudio.tracking.bracket_recovery import attach_bracketed

        attach_bracketed(bracket_rows, tracks, plan, channel, cancel)
    if primary_recovery:
        from guvstudio.tracking.ring_gap import add_ring_gaps, enabled

        if enabled(plan, options):
            progress = None
            if on_frame:

                def progress(frame):
                    on_frame("环边双端补测", 0, 0, frame)

            add_ring_gaps(original_frames, plan, tracks, channel, cancel, progress, drifts=smart_drifts)
    if drift_tracking:
        # A later drift join can renumber either endpoint of an earlier gap.
        plan.pop("gapDiagnostics", None)
        from guvstudio.tracking.motion_join import reconnect

        if on_frame:
            on_frame("双向核对漂移轨迹", 0, 0, None)
        tracks = reconnect(tracks, plan, smart_drifts, channel, cancel)
    plan["cohort_numbers"] = [tr.number for tr in tracks]
    plan["open_identity"] = [
        dict(
            number=tr.number,
            first=min(tr.hits),
            last=tr.last,
            frames=len(tr.hits),
            provisional=tr.tentative,
            possibleNumbers=sorted(tr.possible),
        )
        for tr in tracks
    ]
    return [tr.hits for tr in tracks]


def supplement_reference_branch(frames, plan, options, tracks, cancel):
    """Fill only missing reference-cohort observations with a continuous, uniquely linked detection path."""
    gaps = any(t not in track and frame["objects"] for track in tracks for t, frame in enumerate(frames))
    if not gaps:
        return 0
    temporary = {**plan}
    proposed = open_tracks(frames, temporary, options, cancel)
    by_number = dict(zip(temporary["cohort_numbers"], proposed))

    def agree(a, b, anchor=False):
        dist = np.hypot(a["x"] - b["x"], a["y"] - b["y"])
        small = min(a["r"], b["r"])
        limit = max(0.7, 0.09 * small) if anchor else max(1.75, 0.26 * small)
        return dist <= limit and abs(np.log(a["r"] / b["r"])) < (0.16 if anchor else 0.38)

    compatible = {}
    for i, (number, track) in enumerate(zip(plan["cohort_numbers"], tracks)):
        path = by_number.get(number)
        if not path or 0 not in path or 0 not in track or not agree(path[0], track[0], anchor=True):
            continue
        shared = track.keys() & path.keys()
        if all(agree(path[t], track[t]) for t in shared):
            compatible[i] = path
    added = 0
    for t in range(1, len(frames)):
        cancel()
        contenders = [
            (i, path[t])
            for i, path in compatible.items()
            if t not in tracks[i]
            and t - 1 in tracks[i]
            and t - 1 in path
            and t in path
            and path[t]["open_status"] == "linked"
        ]
        if not contenders:
            continue
        centers = []
        # A known neighbour with a current measurement owns that location. When
        # its position is missing include recent anchors on both sides as a veto.
        for i, track in enumerate(tracks):
            times = (t,) if t in track else (t - 1, t + 1)
            centers.extend((i, track[k]) for k in times if k in track)
        xy = np.array([(o["x"], o["y"]) for _, o in centers], dtype=float).reshape(-1, 2)
        index = cKDTree(xy)
        for i, obj in contenders:
            x, y, r = obj["x"], obj["y"], obj["r"]
            # Near-coincident centers and overlapping comparable-size cores are
            # ambiguous even when both automatic trajectories have high scores.
            near = index.query_ball_point([x, y], max(3.5, 1.5 * r))
            conflict = False
            for k in near:
                owner, other = centers[k]
                separation = np.hypot(other["x"] - x, other["y"] - y)
                if owner != i and separation < max(3.0, 0.55 * (r + min(1.6 * r, other["r"]))):
                    conflict = True
                    break
            if conflict:
                continue
            tracks[i][t] = {**obj, "source": "对照编号 · 连续逐帧检测补证", "reference_supplement": True}
            added += 1
    return added
