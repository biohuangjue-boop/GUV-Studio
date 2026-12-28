"""Per-field reference bands and geometry-only interior sampling.

Small, declarative options can travel in drafts. Widths and evidence come only
from original pixels or a versioned study, never a client-submitted map.
"""

from guvstudio.core.geometry import SIDE
from guvstudio.measurement import region_signal as rs


def normalize(raw=None):
    if raw is None:
        return dict(channelName="", adaptive=False)
    if (
        not isinstance(raw, dict)
        or set(raw) != {"channelName", "adaptive"}
        or type(raw["adaptive"]) is not bool
        or type(raw["channelName"]) is not str
        or len(raw["channelName"]) > 256
        or any(ord(c) < 32 for c in raw["channelName"])
    ):
        raise ValueError("请指定逐视野参考通道名和小球自适应开关。")
    return dict(channelName=raw["channelName"].strip(), adaptive=raw["adaptive"])


def store(options, policy):
    if policy and any(policy.values()):
        options["regionPolicy"] = normalize(policy)
    else:
        options.pop("regionPolicy", None)


def describe(widths, policy, evidence=None):
    info = rs.method(widths)
    if evidence:
        info.update(version=4, calibration=evidence)
    if policy and policy["adaptive"]:
        info.update(version=4, adaptive=True, minimumGapPx=rs.MIN_GAP)
        info["description"] += (
            "以上为基础宽度。仅在完整轮廓的几何内部不足 9 像素时，保持膜带不变，"
            "以 0.5 px 为步长选择仍能容纳 9 像素的最大间隔，最多缩至 1 px。"
            "各通道沿用同一掩膜。缩短间隔后可能混入膜信号，逐球实际间隔见分界明细。"
        )
    return info


def widths_for(field, fallback):
    return rs.normalize(rs.saved_widths(field) if field.get("regionFluorescence") else fallback)


def gap_map(field, frame):
    if (field.get("regionFluorescence") or {}).get("adaptive"):
        return frame.setdefault("regionGaps", {})
    return None


def settle(frame, plan, index, data, info, *, legacy=False, check=lambda: None):
    """Re-read channels once per frame. Preserve non-regional measurements."""
    rows = frame["objects"]
    source = plan["source"]
    widths = rs.normalize(rs.saved_widths({"regionFluorescence": info}))
    gaps = {} if info.get("adaptive") else None
    areas = rs.apertures(
        rs.saved_contours(rows), plan, SIDE, widths, frame.get("neighbourOutlines", ()), gaps=gaps
    )
    if gaps:
        frame["regionGaps"] = gaps
    else:
        frame.pop("regionGaps", None)
    for o in rows:
        o.extend([None] * (26 - len(o)))
        if legacy and len(o) == 26:
            o.append(o[25])
        o[25] = {}
    for c in plan["channels"]:
        check()
        status = plan["availability"][index][c]
        raw = None if status else data.plane(plan["scene"], source.z, plan["times"][index], c)
        for o in rows:
            saved = (
                o[26].get(str(c))
                if widths == rs.DEFAULT
                and not info.get("adaptive")
                and len(o) > 26
                and isinstance(o[26], dict)
                else None
            )
            o[25][str(c)] = rs.measure(raw, areas[o[0]], o[13][str(c)][2], status, saved_pair=saved)


def prepare(plan, data, tracks, first, policy, fallback):
    """Calibrate from the first refined contours before the parallel quantification pass."""
    from guvstudio.core.geometry import track_guv_id
    from guvstudio.review.region_calibration import field_reference

    evidence = None
    if policy["channelName"]:
        rows = []
        # Exactly the outline retained by measurement_rows, before any shape
        # or admission filtering. No dependency on later frame intensities.
        for i, track in enumerate(tracks):
            obj = track.get(0)
            if obj is None:
                continue
            poly = obj.get("poly") if obj["edge_status"].startswith("原图") else obj.get("measured_outline")
            if poly is not None:
                proxy = [None] * 22
                proxy[0], proxy[10], proxy[19] = track_guv_id(plan, i), poly, True
                rows.append(proxy)
        frame = dict(
            sourceFrame=plan["times"][0] + 1,
            objects=rows,
            neighbourOutlines=[o["poly"] for o in (first.get("outsideCohort") or ())],
        )
        evidence = field_reference(plan, data, 0, frame, policy["channelName"], fallback)
    widths = rs.normalize(evidence["widths"] if evidence else fallback)
    plan["regionInfo"] = describe(widths, policy, evidence)
    return widths
