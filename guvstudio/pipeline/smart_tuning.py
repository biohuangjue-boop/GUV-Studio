"""Choose a field's detector and measurement contour from representative raw planes."""

import hashlib
from concurrent.futures import FIRST_COMPLETED, wait
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.core import geometry, models
from guvstudio.imaging import display
from guvstudio.imaging import sources as source_io
from guvstudio.segmentation import detection
from guvstudio.segmentation.auto_strategy import _native_evidence, _shape_flags
from guvstudio.segmentation.multiscale import extend_diameter_pools
from guvstudio.segmentation.outline_selection import choose_outline
from guvstudio.selection.diameter_preview import BASE_DIAMETER, combine_pools, filter_candidates

# Fixed order breaks ties without using runtime or platform-dependent dictionary order.
METHODS = ("edge_circle", "hybrid", "multiscale")
SENSITIVITIES = (1.0, 0.84, 1.18)
SETTINGS = tuple((method, sensitivity) for sensitivity in SENSITIVITIES for method in METHODS)


def _representative(times):
    """Sample both ends and an adjacent central pair, using actual source frame numbers."""
    times = sorted(set(times))
    if len(times) <= 4:
        return times
    middle = (len(times) - 1) / 2
    adjacent = [i for i in range(len(times) - 1) if times[i + 1] == times[i] + 1]
    selected = {times[0], times[-1], times[round(middle)]}
    if adjacent:
        i = min(adjacent, key=lambda j: abs(j + 0.5 - middle))
        selected = {times[0], times[-1], times[i], times[i + 1]}
    return sorted(selected)


def _detections(raw, source, options, cancel, methods=METHODS, sensitivities=SENSITIVITIES):
    """Build the same detector pools as production, sharing the multiscale base."""
    pools = {}
    if not np.any(raw != raw.flat[0]):
        return {(m, s): [] for s in sensitivities for m in methods}
    layer, shape, native = display.resize_plane(raw)
    unit = source_io.spatial_scale(source)
    scale = unit * native / geometry.SIDE
    # Sub-3 additions can only enter the user's interval if its lower bound is below 3.
    floors = (BASE_DIAMETER, 0.1) if options.diameter_min < BASE_DIAMETER else (BASE_DIAMETER,)
    needed_methods = tuple(
        dict.fromkeys((("edge_circle",) if "multiscale" in methods else ()) + tuple(methods))
    )
    for sensitivity in sensitivities:
        groups = {}
        for method in needed_methods:
            cancel()
            trial = replace(options, sensitivity=sensitivity, candidate_mode=method)
            if method == "multiscale":
                groups[method] = extend_diameter_pools(
                    raw, groups["edge_circle"], geometry.SIDE, unit, trial, cancel
                )
            else:
                groups[method] = detection.objects_for_diameters(
                    layer, shape, scale, trial, source.membrane is not None, floors
                )
        for method in methods:
            candidates = groups[method][BASE_DIAMETER]
            if len(floors) == 2:
                candidates = combine_pools(candidates, groups[method][0.1])
            pools[method, sensitivity] = filter_candidates(
                candidates, options.diameter_min, options.diameter_max
            )
    return pools


def _geometry(objects):
    return np.asarray([(o["x"], o["y"], o["r"]) for o in objects], dtype=float).reshape(-1, 3)


def _check_image(raw, source, obj, cache):
    polygon = obj.get("poly")
    key = (obj["x"], obj["y"], obj["r"], None if polygon is None else polygon.tobytes())
    if key in cache:
        return cache[key]
    scale = max(raw.shape) / geometry.SIDE
    edge = _native_evidence(raw, obj, scale, source_io.spatial_scale(source), source.membrane is not None)
    result = (0.0, False, False)
    if edge is not None:
        center, radius, support, ring = edge
        unusual, divided = _shape_flags(raw, center, radius)
        expected = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
        consistent = 0.68 * obj["r"] * scale <= radius <= 1.45 * obj["r"] * scale and np.linalg.norm(
            expected - center
        ) <= max(2.0, 0.30 * radius)
        if consistent and not divided:
            result = (float(support) * (0.58 if unusual else 1.0), bool(ring), bool(unusual))
    cache[key] = result
    return result


def _sample(objects):
    ordered = sorted(objects, key=lambda o: (o["r"], o["y"], o["x"]))
    return [ordered[i] for i in np.linspace(0, len(ordered) - 1, min(36, len(ordered)), dtype=int)]


def _duplicate_count(geom):
    if len(geom) < 2:
        return 0
    tree = cKDTree(geom[:, :2])
    involved = set()
    for i, (x, y, r) in enumerate(geom):
        for j in tree.query_ball_point((x, y), max(1.0, 0.55 * r)):
            if j <= i:
                continue
            other = geom[j]
            small, large = sorted((r, other[2]))
            if small >= 0.64 * large and np.hypot(*(other[:2] - [x, y])) <= max(0.8, 0.55 * small):
                involved.update((i, j))
    return len(involved)


def _distinct_anchors(anchors):
    """Merge repeated checks of one geometric object across detectors and sensitivities."""
    if not anchors:
        return np.empty((0, 3))
    geom = np.asarray(sorted(set(anchors)), dtype=float)
    tree = cKDTree(geom[:, :2])
    kept = []
    covered = set()
    for i, (x, y, r) in enumerate(geom):
        if i in covered:
            continue
        kept.append(i)
        for j in tree.query_ball_point((x, y), max(1.0, 0.35 * r)):
            if 0.75 * r <= geom[j, 2] <= r / 0.75:
                covered.add(j)
    return geom[kept]


def _matches(first, second, drift=(0.0, 0.0), temporal=False):
    """Greedy one-to-one geometric correspondence, prioritizing the closest scaled pair."""
    if not len(first) or not len(second):
        return 0
    tree = cKDTree(second[:, :2])
    edges = []
    centers = first[:, :2] + drift
    reaches = np.maximum(2.5 if temporal else 1.0, (0.75 if temporal else 0.4) * first[:, 2])
    for start in range(0, len(centers), 256):
        chunk = centers[start : start + 256]
        nearby = tree.query_ball_point(chunk, reaches[start : start + len(chunk)])
        sizes = np.fromiter(map(len, nearby), dtype=np.intp, count=len(chunk))
        if not sizes.any():
            continue
        left = np.repeat(np.arange(start, start + len(chunk)), sizes)
        right = np.concatenate([np.asarray(group, dtype=np.intp) for group in nearby if group])
        r1, r2 = first[left, 2], second[right, 2]
        keep = (0.69 * r1 <= r2) & (r2 <= r1 / 0.69)
        left, right = left[keep], right[keep]
        dx, dy = (second[right, :2] - centers[left]).T
        costs = np.hypot(dx, dy) / reaches[left] + 0.3 * np.abs(np.log(second[right, 2] / first[left, 2]))
        edges.extend(zip(costs.tolist(), left.tolist(), right.tolist()))
    left, right = set(), set()
    for _, i, j in sorted(edges):
        if i not in left and j not in right:
            left.add(i)
            right.add(j)
    return len(left)


def _registration(raw):
    layer = display.resize_plane(raw)[0]
    small = cv2.resize(layer, (244, 244), interpolation=cv2.INTER_AREA)
    return small - cv2.GaussianBlur(small, (0, 0), 3)


def _drift(first, second):
    if not np.any(first) or not np.any(second):
        return None
    window = cv2.createHanningWindow((244, 244), cv2.CV_32F)
    shift, response = cv2.phaseCorrelate(first.copy(), second.copy(), window)
    if response < 0.18 or np.hypot(*shift) > 27.5 or not np.all(np.isfinite(shift)):
        return None
    return np.asarray(shift) * (geometry.SIDE / 244)


def _evaluate_frame(raw, source, pools, cancel, *, merge=True):
    evidence = {}
    memo = {}
    for setting, objects in pools.items():
        inspected = _sample(objects)
        scores = []
        verified = []
        rim = 0
        for obj in inspected:
            cancel()
            support, ring, unusual = _check_image(raw, source, obj, memo)
            scores.append(support)
            if support >= 0.60 and not unusual:
                verified.append((obj["x"], obj["y"], obj["r"]))
                rim += int(ring)
        geom = _geometry(objects)
        evidence[setting] = dict(
            geom=geom,
            checked=len(scores),
            supported=sum(v >= 0.60 for v in scores),
            support_sum=sum(scores),
            rim=rim,
            duplicate=_duplicate_count(geom),
            verified=verified,
        )
    if merge:
        _merge_evidence(evidence)
    return evidence


def _merge_evidence(evidence):
    anchors = _distinct_anchors([point for row in evidence.values() for point in row["verified"]])
    for row in evidence.values():
        row["matched"] = _matches(anchors, row["geom"])
        row["anchors"] = len(anchors)


def _summarize(setting, evaluated, drift_pairs):
    rows = [frame[setting] for frame in evaluated.values()]
    checked = sum(row["checked"] for row in rows)
    supported = sum(row["supported"] for row in rows)
    counted = sum(len(row["geom"]) for row in rows)
    anchors = sum(row["anchors"] for row in rows)
    matched = sum(row["matched"] for row in rows)
    coverage = matched / max(1, anchors)
    quality = supported / max(1, checked)
    mean_support = sum(row["support_sum"] for row in rows) / max(1, checked)
    overlap = sum(row["duplicate"] for row in rows) / max(1, counted)
    linked = possible = 0
    for a, b, delta in drift_pairs:
        left, right = evaluated[a][setting]["geom"], evaluated[b][setting]["geom"]
        linked += 2 * _matches(left, right, delta, temporal=True)
        possible += len(left) + len(right)
    temporal = linked / possible if possible else None
    # Quantity alone earns no credit: coverage is relative to unique image-supported
    # positions, with a harmonic penalty when additional detections have poor evidence.
    harmonic = 2 * quality * coverage / (quality + coverage) if quality + coverage else 0.0
    score = (0.83 * harmonic + 0.17 * mean_support) * (1 - 0.45 * overlap)
    if temporal is not None:
        score *= 0.84 + 0.16 * temporal
    return dict(
        candidate_mode=setting[0],
        multiscale_base="edge_circle" if setting[0] == "multiscale" else None,
        sensitivity=setting[1],
        score=round(100 * score, 4),
        candidates=counted,
        checked=checked,
        supported=supported,
        anchors=anchors,
        anchor_coverage=round(coverage, 5),
        mean_support=round(mean_support, 5),
        duplicate_fraction=round(overlap, 5),
        temporal_consistency=None if temporal is None else round(temporal, 5),
        rim_support=sum(row["rim"] for row in rows),
    )


def _select_trial(trials, max_frame_anchors):
    """Favor coverage of credible raw boundaries before comparing nearby configurations."""
    initial = max(trials, key=lambda r: r["score"])
    for row in trials:
        # Sufficient positive examples and a minimum image-supported fraction rule
        # out very permissive noisy pools as benchmarks for attainable coverage.
        fraction = row["supported"] / max(1, row["checked"])
        row["credible_for_coverage"] = (
            row["supported"] >= 5
            and fraction >= 0.30
            and row["mean_support"] >= 0.35
            and row["duplicate_fraction"] <= 0.30
        )
        row["support_fraction"] = round(fraction, 5)
    credible = [r for r in trials if r["credible_for_coverage"]]
    used = bool(credible) and initial["anchors"] >= 10 and max_frame_anchors >= 5
    total = initial["anchors"]

    # Compare integer matches so a configuration exactly on the 90% boundary is included.
    def matches(row):
        return round(row["anchor_coverage"] * total)

    best_count = max((matches(r) for r in credible), default=0)
    best = best_count / max(1, total)
    floor = 0.90 * best if used else None
    for row in trials:
        row["meets_coverage_floor"] = (
            (row["credible_for_coverage"] and 10 * matches(row) >= 9 * best_count) if used else None
        )
    eligible = [r for r in trials if r["meets_coverage_floor"]] if used else trials
    selected = max(eligible, key=lambda r: r["score"])

    def decision(row):
        return {
            key: row[key]
            for key in (
                "candidate_mode",
                "multiscale_base",
                "sensitivity",
                "score",
                "anchor_coverage",
                "support_fraction",
            )
        }

    rule = dict(
        applied=used,
        changed=selected is not initial,
        best_credible_coverage=best,
        relative_coverage_floor=0.90,
        coverage_floor=None if floor is None else round(floor, 6),
        preliminary=decision(initial),
        final=decision(selected),
        eligible_count=len(eligible),
        score_drop=round(initial["score"] - selected["score"], 4),
        evidence_criteria=dict(
            min_anchors=10,
            min_max_frame_anchors=5,
            min_supported=5,
            min_support_fraction=0.30,
            min_mean_support=0.35,
            max_duplicate_fraction=0.30,
        ),
    )
    return selected, rule


def _outlines(planes, pools, selected, source, cancel, progress=None):
    combined = {
        k: dict(method=k, checked=0, supported=0, stable=0, score=0.0) for k in ("rim", "disk", "edge_circle")
    }
    for i, (t, raw) in enumerate(planes, 1):
        cancel()
        if progress:
            progress(f"正式面积轮廓验证 · 代表帧 {i}/{len(pools)} · 原始第 {t + 1} 帧")
        _, report = choose_outline(raw, pools[t][selected], source, cancel)
        for method, row in combined.items():
            result = report["modes"][method]
            for k in ("checked", "stable", "supported"):
                row[k] += result[k]
            row["score"] += result["score"] * result["checked"]
    for row in combined.values():
        row["score"] = round(row["score"] / max(1, row["checked"]), 4)
    preference = (
        ("rim", "disk", "edge_circle") if source.membrane is not None else ("disk", "rim", "edge_circle")
    )
    best = max(r["score"] for r in combined.values())
    method = next(
        k
        for k in preference
        if combined[k]["score"] >= max(0.0, best - 3.0) and (not best or combined[k]["score"] > 0)
    )
    return method, list(combined.values())


def _read_sample(
    source, scene, t, locator, options, settings, stop_file, cancel=None, *, part=False, register=True
):
    """Return geometry, raw-image checks, and exactly the candidates required by choose_outline."""
    if cancel is None:
        next_check = 0.0

        def cancel():
            nonlocal next_check
            now = perf_counter()
            if now >= next_check:
                next_check = now + 0.15
                if stop_file.exists():
                    raise models.Cancelled("已取消校准")

    cancel()
    raw = source_io.source_data(source).plane(scene, source.z, t, locator)
    groups = {}
    for sensitivity in dict.fromkeys(s for _, s in settings):
        methods = [m for m, s in settings if s == sensitivity]
        groups.update(_detections(raw, source, options, cancel, methods, (sensitivity,)))
    evidence = _evaluate_frame(raw, source, groups, cancel, merge=not part)
    probes = {}
    for key, objects in groups.items():
        ordered = sorted(objects, key=lambda o: o["r"])
        indices = np.linspace(0, len(ordered) - 1, min(24, len(ordered)), dtype=int)
        probes[key] = [ordered[i] for i in indices]
    return evidence, probes, _registration(raw) if register else None


def _work_units(jobs, workers):
    """Keep the shared edge base within each sensitivity and schedule long jobs first."""
    split = workers > len(jobs)
    spare = workers - sum(len({s for _, s in settings}) for settings in jobs.values())
    units = []
    for t, settings in jobs.items():
        groups = {}
        for key in settings:
            groups.setdefault(key[1] if split else None, []).append(key)
        # A reuse check often compares edge and hybrid at just one sensitivity.
        # Keep edge + multiscale together since they share the same base detections.
        if spare > 0:
            for s, group in list(groups.items()):
                if len(group) > 1 and ("hybrid", s) in group:
                    group.remove(("hybrid", s))
                    groups["hybrid", s] = [("hybrid", s)]
                    spare -= 1
                    if not spare:
                        break
        for i, group in enumerate(groups.values()):
            units.append((t, group, len(groups), i == 0))

    def cost(unit):
        settings = unit[1]
        return (any(m == "multiscale" for m, s in settings), max(s for m, s in settings), len(settings))

    return sorted(units, key=cost, reverse=True)


def _collect(plan, options, jobs, cancel, pool, progress, stage, evaluated, probes, registrations):
    source = plan["source"]

    def completed(t, result, index, detail=""):
        rows, samples, reg = result
        evaluated.setdefault(t, {}).update(rows)
        probes.setdefault(t, {}).update(samples)
        registrations[t] = reg
        if progress:
            progress(f"{stage}{detail} · 代表帧 {index}/{len(jobs)} 已完成 · 原始第 {t + 1} 帧")

    if not jobs:
        return
    if progress:
        nums = "、".join(str(t + 1) for t in jobs)
        progress(f"{stage} · 代表帧 0/{len(jobs)} · 原始帧 {nums}")
    args = (source, plan["scene"])
    if pool is None:
        for i, (t, settings) in enumerate(jobs.items(), 1):
            if progress:
                progress(f"{stage} · 正在比较代表帧 {i}/{len(jobs)} · 原始第 {t + 1} 帧")
            completed(t, _read_sample(*args, t, plan["locator"], options, settings, None, cancel), i)
        return
    with TemporaryDirectory(prefix="guv-calibration-") as tmp:
        stop = Path(tmp) / "cancel"
        futures = {}
        try:
            units = _work_units(jobs, options.workers)
            parts = {}
            if progress and len(units) > len(jobs):
                progress(f"{stage} · 并行校准 0/{len(units)} · 代表帧 0/{len(jobs)}")
            for t, settings, n, register in units:
                cancel()
                future = pool.submit(
                    _read_sample,
                    *args,
                    t,
                    plan["locator"],
                    options,
                    settings,
                    stop,
                    part=n > 1,
                    register=register,
                )
                futures[future] = (t, n)
            pending = set(futures)
            count = finished = 0
            while pending:
                cancel()
                done, pending = wait(pending, timeout=0.20, return_when=FIRST_COMPLETED)
                for f in done:
                    finished += 1
                    t, n = futures[f]
                    result = f.result()
                    if n > 1:
                        bucket = parts.setdefault(t, [])
                        bucket.append(result)
                        if len(bucket) < n:
                            if progress:
                                progress(
                                    f"{stage} · 并行校准 {finished}/{len(units)} · 代表帧 {count}/{len(jobs)}"
                                )
                            continue
                        # Compare against all methods on this frame, in the original
                        # order, regardless of which worker returned first.
                        rows = {k: r for group, _, _ in bucket for k, r in group.items()}
                        samples = {k: r for _, group, _ in bucket for k, r in group.items()}
                        rows = {k: rows[k] for k in jobs[t]}
                        _merge_evidence(rows)
                        result = (
                            rows,
                            {k: samples[k] for k in jobs[t]},
                            next(reg for _, _, reg in bucket if reg is not None),
                        )
                        del parts[t]
                    count += 1
                    detail = f" · 并行校准 {finished}/{len(units)}" if len(units) > len(jobs) else ""
                    completed(t, result, count, detail)
        except BaseException:
            stop.touch()
            for f in futures:
                f.cancel()
            wait(futures)
            raise


def _prior_row(prior, settings, options, manual, data, source, locator):
    if not isinstance(prior, dict):
        return None
    selected = prior.get("selected") or {}
    setting = (selected.get("candidate_mode"), selected.get("sensitivity"))
    if (
        prior.get("unit") != source_io.spatial_unit(source)
        or prior.get("locator_channel") != data.channel_names[locator]
        or prior.get("has_membrane_channel") != (source.membrane is not None)
        or prior.get("diameter_min") != options.diameter_min
        or prior.get("diameter_max") != options.diameter_max
        or prior.get("manual_overrides", {}) != manual
        or setting not in settings
        or prior.get("empty")
        or prior.get("no_edge_evidence")
        or not selected.get("segmentation_strategy")
    ):
        return None
    return next(
        (
            r
            for r in prior.get("trials", [])
            if (r["candidate_mode"], r["sensitivity"]) == setting
            and r.get("supported", 0) >= 5
            and r.get("checked", 0) >= 5
        ),
        None,
    )


def _probe_settings(setting, settings, t, central):
    """Challenge apparent coverage with an independent method and a sensitivity/scale stress test."""
    method, sensitivity = setting

    def most_sensitive(name):
        return max((s for s in settings if s[0] == name), key=lambda s: s[1], default=None)

    other = "edge_circle" if method == "hybrid" else "hybrid"
    tests = [setting, most_sensitive(other)]
    if t == central:
        tests.extend((most_sensitive(method), most_sensitive("multiscale")))
    return list(dict.fromkeys(key for key in tests if key is not None))


def _reuse_checks(ordered, setting, baseline, drift_pairs):
    summary = _summarize(setting, ordered, drift_pairs)
    checks = []
    challengers = {}
    for t, rows in ordered.items():
        row = rows[setting]
        # Anchors from independent image-supported fits; compare across size groups, not field population.
        independent = _distinct_anchors([v for k, r in rows.items() if k != setting for v in r["verified"]])
        strata = np.array_split(independent[np.argsort(independent[:, 2])], 2)
        coverage = [_matches(group, row["geom"]) / len(group) if len(group) else None for group in strata]
        checks.append(
            dict(
                frame=t + 1,
                anchors=len(independent),
                size_group_coverage=coverage,
                checked=row["checked"],
                supported=row["supported"],
                matched=row["matched"],
                total_anchors=row["anchors"],
            )
        )
        for other in rows:
            if other != setting:
                challengers.setdefault(other, {})[t] = rows
    for check in checks:
        if check["checked"] < 5 or check["supported"] < max(3, 0.30 * check["checked"]):
            return checks, "代表帧缺少足够的清晰边界"
        if any(v is not None and v < 0.78 for v in check["size_group_coverage"]) and check["anchors"] >= 12:
            return checks, "独立找球方法发现有一组尺寸的清晰位置未被充分覆盖"
    if not any(c["anchors"] >= 8 for c in checks):
        return checks, "独立边缘证据不足"
    support = summary["supported"] / max(1, summary["checked"])
    if (
        support < max(0.35, baseline["supported"] / baseline["checked"] - 0.14)
        or summary["mean_support"] < max(0.35, baseline["mean_support"] - 0.12)
        or summary["duplicate_fraction"] > min(0.28, baseline["duplicate_fraction"] + 0.08)
    ):
        return checks, "相对校准基准，边界支持下降或重复检出增多"
    if summary["anchor_coverage"] < max(0.80, baseline["anchor_coverage"] - 0.07):
        return checks, "图像支持位置的总体覆盖下降"
    for competing, subset in challengers.items():
        # Compare both detectors on exactly the same raw frames and supported locations.
        pairs = [p for p in drift_pairs if p[0] in subset and p[1] in subset]
        a = _summarize(setting, subset, pairs)
        b = _summarize(competing, subset, pairs)
        if b["supported"] < 5 or b["anchors"] < 12:
            continue
        gain = b["anchor_coverage"] - a["anchor_coverage"]
        stronger = b["score"] - a["score"]
        if (gain >= 0.065 and stronger >= -1.0) or (gain >= -0.01 and stronger >= 6.0):
            return checks, "对照方法发现更多有原图支持的位置或更可靠的边界"
    previous = baseline.get("temporal_consistency")
    current = summary["temporal_consistency"]
    if previous is not None and (current is None or current < previous - 0.16):
        return checks, "相邻帧之间的定位一致性下降"
    return checks, None


def _geom_hash(row):
    return hashlib.sha256(np.asarray(row["geom"], dtype="<f8").tobytes()).hexdigest()


def _changed_samples(evaluated, setting, prior):
    if prior.get("_same_field") is not True:
        return list(evaluated)
    history = {r["number"]: r for r in prior["frames"]}
    hashes = prior.get("geometry_sha256", {})
    changed = []
    for t, settings in evaluated.items():
        row = settings[setting]
        old = history.get(t + 1)
        if str(t + 1) in hashes:
            known = hashes[str(t + 1)] == _geom_hash(row)
        else:
            # Legacy trials on the verified same source/scene contain these measurements.
            known = (
                old
                and len(row["geom"]) == old["candidates"]
                and row["checked"] == old["checked"]
                and row["supported"] == old["supported"]
            )
        if not known:
            changed.append(t)
    return changed


def _sensitivity_check(
    plan, options, setting, settings, prior, changed, rows, pools, registrations, cancel, pool, progress
):
    """Test neighboring sensitivities on newly seen raw frames, including candidates beyond statistical bounds."""
    ladder = sorted(k for k in settings if k[0] == setting[0])
    index = ladder.index(setting)
    neighbors = ladder[max(0, index - 1) : index] + ladder[index + 1 : index + 2]
    if not neighbors or not changed:
        return [], None
    bounded = bool(options.diameter_min or options.diameter_max)
    if bounded:
        # IDs use all detected sizes; calibration restricted to the statistical interval can conceal fragmentation.
        test_rows = {}
        test_options = replace(options, diameter_min=0.0, diameter_max=0.0)
        jobs = {t: [setting, *neighbors] for t in changed}
        _collect(plan, test_options, jobs, cancel, pool, progress, "核对全场相邻灵敏度", test_rows, {}, {})
    else:
        test_rows = rows
        jobs = {t: [k for k in neighbors if k not in rows[t]] for t in changed}
        _collect(
            plan,
            options,
            {t: keys for t, keys in jobs.items() if keys},
            cancel,
            pool,
            progress,
            "核对新图相邻灵敏度",
            rows,
            pools,
            registrations,
        )
    prior_scores = {(x["candidate_mode"], x["sensitivity"]): x for x in prior["trials"]}
    selected = prior_scores[setting]
    margin = 100 * np.sqrt(0.25 / max(1, selected["checked"]))
    historical_support = selected["supported"] / max(1, selected["checked"])
    diagnostics = []
    failure = None
    for t in changed:
        a = test_rows[t][setting]
        for key in neighbors:
            b = test_rows[t][key]
            matched = _matches(a["geom"], b["geom"])
            disagreement = 1 - 2 * matched / max(1, len(a["geom"]) + len(b["geom"]))
            share = lambda row: row["supported"] / max(1, row["checked"])
            old_alt = prior_scores.get(key, {})
            plausible = bool(
                old_alt.get("credible_for_coverage")
                and old_alt.get("meets_coverage_floor") is not False
                and old_alt["score"] >= selected["score"] - margin
            )
            # Focus on independently corroborated alternatives or settings indistinguishable at trial sample size.
            confidence_gain = share(b) - share(a)
            inside = rows[t][setting]
            decline = historical_support - share(inside)
            diagnostics.append(
                dict(
                    frame=t + 1,
                    sensitivity=key[1],
                    all_sizes=bounded,
                    prior_near_tie=plausible,
                    corresponding=matched,
                    original_count=len(a["geom"]),
                    other_count=len(b["geom"]),
                    geometric_disagreement=round(disagreement, 4),
                    supported=round(share(a), 4),
                    alternative_supported=round(share(b), 4),
                    support_decline=round(decline, 4),
                )
            )
            if (
                b["supported"] >= 5
                and disagreement > 0.06
                and (confidence_gain >= 0.10 or (plausible and (decline > 0.10 or disagreement > 0.12)))
            ):
                failure = "新增或变化帧对相邻灵敏度敏感，清晰候选或全场定位存在实质差异"
    return diagnostics, failure


def tune_field(
    plan, options, cancel, progress=None, *, strategy=None, prior=None, pool=None, cache_exact=False
):
    """Resolve one fixed detector, sensitivity and contour for this field's formal run."""
    start = perf_counter()
    source = plan["source"]
    data = source_io.source_data(source)
    locator = plan["locator"]
    manual = strategy or {}
    if manual.get("candidate_mode") == "free_outline":
        selected = dict(
            candidate_mode="free_outline",
            multiscale_base=None,
            sensitivity=manual.get("sensitivity", 1.0),
            segmentation_strategy=manual.get("segmentation_strategy", "free_outline"),
            area_boundary=manual.get("area_boundary", "follow"),
            center_method=manual.get("center_method", "centroid"),
        )
        selected.update({k: manual[k] for k in ("core", "smart_bridge") if k in manual})
        reason = "按用户指定的原图轮廓检测，逐帧验证闭合边界。"
        if progress:
            progress(reason)
        return replace(options, **selected), dict(
            version=2,
            calibration_field=plan.get("key"),
            selected=selected,
            representative_frames=[],
            trials=[],
            outline_trials=[],
            frames=[],
            manual_overrides=manual,
            diameter_min=options.diameter_min,
            diameter_max=options.diameter_max,
            unit=source_io.spatial_unit(source),
            has_membrane_channel=source.membrane is not None,
            locator_channel=data.channel_names[locator],
            reuse=dict(decision="manual", reason=reason),
            reason=reason,
            seconds=round(perf_counter() - start, 3),
        )
    methods = (manual["candidate_mode"],) if "candidate_mode" in manual else METHODS
    sensitivities = (manual["sensitivity"],) if "sensitivity" in manual else SENSITIVITIES
    settings = [(m, s) for s in sensitivities for m in methods]
    available = [t for t, status in zip(plan["times"], plan["availability"]) if status[locator] is None]
    if manual.get("keyframes"):
        sampled = [n - 1 for n in manual["keyframes"]]
        missing = [t + 1 for t in sampled if t not in available]
        if missing:
            raise ValueError(f"{plan['label']} 的定位通道缺少校准关键帧 {missing}，请检查原始帧号。")
    else:
        sampled = _representative(available)
    cache_path = None
    if cache_exact and sampled:
        from guvstudio.pipeline import calibration_cache

        cache_path = calibration_cache.location(plan, options, manual, sampled, data, cancel, prior=prior)
        cached = calibration_cache.read(cache_path)
        if cached is not None:
            if progress:
                progress("代表帧像素、设置与校准依据一致，采用本视野已验证的校准结果")
            cached.update(
                exactCache=True,
                originalSeconds=cached.get("seconds"),
                seconds=round(perf_counter() - start, 3),
            )
            return replace(options, **cached["selected"]), cached
    evaluated = {}
    pools = {}
    registrations = {}
    adjacent = [(a, b) for a, b in zip(sampled, sampled[1:]) if b == a + 1]

    def motion():
        return [
            (a, b, delta)
            for a, b in adjacent
            if (delta := _drift(registrations[a], registrations[b])) is not None
        ]

    outline_cache = {}

    def outlines_for(setting):
        if "segmentation_strategy" in manual:
            return manual["segmentation_strategy"], []
        if setting not in outline_cache:
            if progress:
                progress("代表帧轮廓验证 · 比较膜峰、外侧边缘与圆形约束")
            planes = ((t, data.plane(plan["scene"], source.z, t, locator)) for t in sampled)
            outline_cache[setting] = _outlines(planes, pools, setting, source, cancel, progress)
        return outline_cache[setting]

    baseline = _prior_row(prior, settings, options, manual, data, source, locator)
    reuse = dict(decision="full", reason="使用代表帧执行完整校准", checks=[])
    if prior is not None:
        reuse.update(decision="recalibrated", reason="上次校准缺少可复用的证据或参数已变动")
    if baseline and sampled:
        setting = baseline["candidate_mode"], baseline["sensitivity"]
        mid = sampled[len(sampled) // 2]
        jobs = {t: _probe_settings(setting, settings, t, mid) for t in sampled}
        _collect(
            plan, options, jobs, cancel, pool, progress, "快速核查已有校准", evaluated, pools, registrations
        )
        evaluated = {t: evaluated[t] for t in sampled}
        drift_pairs = motion()
        checks, failure = _reuse_checks(evaluated, setting, baseline, drift_pairs)
        reuse.update(
            checks=checks,
            prior_selection=dict(prior["selected"]),
            prior_support=baseline["supported"] / baseline["checked"],
            prior_coverage=baseline["anchor_coverage"],
        )
        if not failure:
            changed = _changed_samples(evaluated, setting, prior)
            reuse["sensitivity_checks"], failure = _sensitivity_check(
                plan,
                options,
                setting,
                settings,
                prior,
                changed,
                evaluated,
                pools,
                registrations,
                cancel,
                pool,
                progress,
            )
            reuse["changed_frames"] = [t + 1 for t in changed]
        if not failure:
            outline, outlines = outlines_for(setting)
            previous = next((r for r in prior.get("outline_trials", []) if r["method"] == outline), None)
            current = next((r for r in outlines if r["method"] == outline), None)
            if outline != prior["selected"]["segmentation_strategy"]:
                failure = "原图更支持另一种尺寸边界"
            elif current and (
                not previous
                or current["stable"] < 3
                or current["stable"] / max(1, current["checked"])
                < previous["stable"] / max(1, previous["checked"]) - 0.16
            ):
                failure = "所选面积轮廓在改变初始半径后缺少可重复证据"
        if failure:
            reuse.update(reason=failure)
            if progress:
                progress("快速核查触发完整校准 · " + failure)
        else:
            reuse.update(decision="reused", reason="代表帧的独立位置、边缘、轮廓和可用的时序证据通过核查")
    if reuse["decision"] == "reused":
        winner = _summarize(setting, evaluated, drift_pairs)
        trials = [winner]
        _, rule = _select_trial(trials, 0)
    else:
        jobs = {t: [k for k in settings if k not in evaluated.get(t, {})] for t in sampled}
        _collect(
            plan,
            options,
            {t: keys for t, keys in jobs.items() if keys},
            cancel,
            pool,
            progress,
            "完整校准找球方法和灵敏度",
            evaluated,
            pools,
            registrations,
        )
        evaluated = {t: evaluated[t] for t in sampled}
        if baseline:
            for rows in evaluated.values():
                _merge_evidence(rows)
        drift_pairs = motion()
        trials = [_summarize(k, evaluated, drift_pairs) for k in settings]
        max_anchors = max((rows[settings[0]]["anchors"] for rows in evaluated.values()), default=0)
        winner, rule = _select_trial(trials, max_anchors)
        setting = winner["candidate_mode"], winner["sensitivity"]
        outline, outlines = outlines_for(setting)
    cancel()
    options = replace(
        options,
        candidate_mode=setting[0],
        multiscale_base=winner["multiscale_base"],
        sensitivity=setting[1],
        segmentation_strategy=outline,
        area_boundary=manual.get("area_boundary", "follow"),
    )
    options = replace(
        options, **{k: manual[k] for k in ("center_method", "core", "smart_bridge") if k in manual}
    )
    empty = all(not row["candidates"] for row in trials)
    no_evidence = not winner["supported"]
    flags = []
    if not sampled:
        flags.append("此视野没有可读取的定位帧")
    elif empty:
        flags.append("代表帧中没有符合直径范围的候选")
    elif no_evidence:
        flags.append("范围内候选缺乏清晰原图边缘")
    elif winner["supported"] < 5:
        flags.append("可核对的原图轮廓少于 5 个")
    elif winner["score"] < 40:
        flags.append("方法的综合原图证据较弱")
    if rule["changed"] and (rule["score_drop"] >= 10 or winner["support_fraction"] < 0.5):
        flags.append("扩大有效位置覆盖后，部分候选的单球边缘较弱，建议核对弱膜与邻球")
    if winner["anchors"] >= 10 and winner["anchor_coverage"] < 0.75:
        flags.append(
            f"所选方法覆盖代表帧内约 {winner['anchor_coverage']:.0%} 的图像支持位置，建议重点核对漏检"
        )
    picked = next((row for row in outlines if row["method"] == outline), None)
    if not empty and picked and not picked["supported"]:
        flags.append("代表帧缺少合格的正式面积轮廓")
    if reuse["decision"] == "reused":
        reason = "沿用已有校准。" + reuse["reason"] + "。"
    elif rule["applied"]:
        reason = (
            f"原图支持位置覆盖门槛 {rule['coverage_floor']:.1%}（最佳可信覆盖的 90%）。"
            f"综合分初选覆盖 {rule['preliminary']['anchor_coverage']:.1%}，最终覆盖 {winner['anchor_coverage']:.1%}。"
        )
    else:
        reason = "代表帧证据不足以启用覆盖门槛，按原图边缘与可用跨帧证据比较。"
    if flags:
        reason += "。".join(flags) + "。"
    elif reuse["decision"] != "reused":
        reason += "在合格方案中选取原图和时序综合分较高的配置。"
    selected = {
        k: getattr(options, k)
        for k in (
            "candidate_mode",
            "multiscale_base",
            "sensitivity",
            "segmentation_strategy",
            "area_boundary",
        )
    }
    selected.update(
        {k: getattr(options, k) for k in ("center_method", "core", "smart_bridge") if k in manual}
    )
    audit = dict(
        version=2,
        calibration_field=plan.get("key"),
        geometry_sha256={str(t + 1): _geom_hash(evaluated[t][setting]) for t in sampled},
        coverage_selection=rule,
        representative_frames=[t + 1 for t in sampled],
        adjacent_pairs=[[a + 1, b + 1] for a, b in adjacent],
        registered_pairs=[[a + 1, b + 1] for a, b, _ in drift_pairs],
        unit=source_io.spatial_unit(source),
        diameter_min=options.diameter_min,
        diameter_max=options.diameter_max,
        locator_channel=data.channel_names[locator],
        has_membrane_channel=source.membrane is not None,
        selected=selected,
        trials=trials,
        outline_trials=outlines,
        empty=empty,
        no_edge_evidence=no_evidence,
        needs_review=bool(flags),
        reason=reason,
        reuse=reuse,
        frames=[
            dict(
                number=t + 1,
                candidates=len(evaluated[t][setting]["geom"]),
                checked=evaluated[t][setting]["checked"],
                supported=evaluated[t][setting]["supported"],
                anchors=evaluated[t][setting]["anchors"],
            )
            for t in sampled
        ],
        seconds=round(perf_counter() - start, 3),
    )
    if manual:
        audit.update(
            manual_overrides=manual, keyframe_source="manual" if "keyframes" in manual else "automatic"
        )
    if cache_path is not None:
        calibration_cache.write(cache_path, audit)
    return options, audit
