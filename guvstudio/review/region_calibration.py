"""One-off calibration on raw reference signal, deliberately independent of selection and tracking."""

from collections import Counter
from math import ceil, floor, isfinite
from statistics import median

from guvstudio.measurement import region_signal

MAX_TARGETS = 24
REFERENCE_POOL = 512


def _targets(contours, limit=MAX_TARGETS):
    # A deterministic, evenly spaced sample in native observation order. No
    # enrichment by peak brightness, diameter, stability or ranking.
    ids = sorted(key for key, i in contours.index.items() if contours.objects[i][1]["poly"] is not None)
    if len(ids) <= limit:
        return ids
    return [ids[round(i * (len(ids) - 1) / (limit - 1))] for i in range(limit)]


def _usable(contours, key, widths):
    aperture = contours.aperture(key, widths)
    return not isinstance(aperture, str) and all(not m[2] for m in aperture[1][:2])


def _middle(proposals):
    return [floor(2 * median(p["widths"][i] for p in proposals) + 0.5) / 2 for i in range(3)]


def calibrate(raw, contours, track, mode):
    from guvstudio.measurement.membrane_profile import infer

    ids = (
        [track]
        if mode == "single"
        else _targets(contours, REFERENCE_POOL if mode == "reference" else MAX_TARGETS)
    )
    proposals = []
    failed = Counter()
    last = {}
    for key in ids:
        result = infer(raw, contours, key)
        last = dict(result, representative=key)
        if not result["ok"]:
            failed[result["reason"]] += 1
            continue
        widths = list(region_signal.normalize(result["widths"]))
        if not _usable(contours, key, widths):
            failed["按建议划分后，膜区或内部没有足够的独立像素。"] += 1
            continue
        proposals.append(dict(last, widths=widths))
    if mode == "single" and proposals:
        return dict(proposals[0], scope=mode, accepted=1, examined=1)
    if mode == "reference" and proposals:
        # A deliberately separate, explicit single-object fallback. Do not
        # label the selected observation as agreement among multiple objects.
        center = [median(p["widths"][i] for p in proposals) for i in range(3)]
        chosen = min(
            proposals,
            key=lambda p: (
                sum(abs(x - y) for x, y in zip(p["widths"], center, strict=True)),
                -p["support"],
                p["representative"],
            ),
        )
        return dict(
            chosen,
            scope=mode,
            examined=len(ids),
            accepted=len(proposals),
            reason="从单独通过的球中，选取宽度最接近三项中位数的一颗作为参考。未采用多球共识。",
        )
    support = []
    if proposals:
        center = _middle(proposals)
        # Demand agreement both on the rim and on where the interior begins.
        for proposal in proposals:
            widths = proposal["widths"]
            if all(
                abs(a - b) <= max(1.0, 0.35 * b)
                for a, b in zip(
                    [*widths[:2], widths[0] + widths[2]], [*center[:2], center[0] + center[2]], strict=True
                )
            ):
                support.append(proposal)
    if len(support) >= max(3, ceil(len(ids) / 3), ceil(len(proposals) * 0.6)):
        widths = _middle(support)
        usable = [r for r in support if _usable(contours, r["representative"], widths)]
        if len(usable) >= max(3, ceil(len(ids) / 3), ceil(len(proposals) * 0.6)):
            typical = min(
                usable, key=lambda item: sum(abs(a - b) for a, b in zip(item["widths"], widths, strict=True))
            )
            return dict(
                typical,
                scope=mode,
                widths=widths,
                exampleWidths=typical["widths"],
                accepted=len(usable),
                clampedCount=sum(bool(p.get("clamped")) for p in usable),
                examined=len(ids),
                acceptedIds=[p["representative"] for p in usable],
                reason="采用通过一致性检查的多球宽度中位数。曲线与扇区检验只代表其中一颗。",
            )
    if mode == "single":
        reason = failed.most_common(1)[0][0]
    elif mode == "reference":
        reason = "本帧未找到通过检查的参考球。请切换通道或手动设置。"
        last = {}
    else:
        reason = "本帧没有足够多宽度一致的清晰膜峰。请试用单球、切换通道或手动设置。"
        if failed:
            reason += " 常见原因：" + failed.most_common(1)[0][0]
        last = {}
    return dict(
        last,
        ok=False,
        scope=mode,
        reason=reason,
        widths=None,
        accepted=0,
        examined=len(ids),
        profile=last.get("profile", []),
        method=last.get("method", ""),
        peakPx=last.get("peakPx"),
        p=last.get("p"),
        support=last.get("support", 0),
        total=last.get("total", 0),
        inside=last.get("inside"),
        outside=last.get("outside"),
    )


def coverage(raw, contours, rows, channel, widths, *, adaptive=False):
    """Check the same two raw-channel masks used in remeasurement, on this frame only."""
    keys = _targets(contours, REFERENCE_POOL)
    before = after = lost = gained = small = 0
    gaps = {} if adaptive else None
    extra = 0
    for key in keys:
        saved = region_signal.from_observation(rows[key], channel)
        measured = region_signal.measure(raw, contours.aperture(key, widths, gaps=gaps), None, None)
        if gaps is not None and key in gaps and measured[5] is not None:
            extra += 1
        old_ok = saved[0] is not None and saved[5] is not None
        new_ok = measured[0] is not None and measured[5] is not None
        before += int(old_ok)
        after += int(new_ok)
        lost += int(old_ok and not new_ok)
        gained += int(new_ok and not old_ok)
        small += int(old_ok and measured[9] == "有效像素不足")
    total = sum(contours.objects[i][1]["poly"] is not None for i in contours.index.values())
    result = dict(
        total=total, checked=len(keys), before=before, after=after, lost=lost, gained=gained, small=small
    )
    if adaptive:
        result.update(adjusted=len(gaps), extraInterior=extra)
    return result


def different_fields(fields, field):
    def geometry(f):
        boundary = f.get("areaBoundary") or "follow"
        return (
            "circle" if f.get("circleSize") else f.get("outlineMethod") if boundary == "follow" else boundary,
            f.get("spatialUnit"),
            f.get("pixelScale"),
        )

    return sum(geometry(f) != geometry(field) for f in fields if f["key"] != field["key"])


def audit(source, widths, suggestion=None):
    """Keep the applied reference evidence only while the calibrated widths still match."""
    chosen = suggestion if suggestion is not None else source.get("regionCalibration")
    if not chosen or chosen.get("widths") != list(widths):
        return None
    return {
        k: v
        for k, v in chosen.items()
        if k not in {"profile", "token"} and not (isinstance(v, float) and not isfinite(v))
    }


def field_reference(plan, data, index, frame, name, fallback, *, preview=False, adaptive=False, frozen=None):
    """One independent anchor per field. Never substitute another channel or field."""
    from guvstudio.core.geometry import SIDE

    base = dict(
        field=plan["key"],
        label=plan["label"],
        frame=frame["sourceFrame"],
        channelName=name,
        ok=False,
        scope="fixed",
        accepted=0,
        examined=0,
        widths=list(fallback),
    )
    valid = [
        c
        for c in plan["channels"]
        if str(data.channel_names.get(c, "")).strip().casefold() == name.casefold()
    ]
    if len(valid) != 1:
        return dict(base, reason="同名通道不存在或名称重复。")
    channel = valid[0]
    base["channel"] = channel
    source = plan["source"]
    if channel == getattr(source, "brightfield", None):
        return dict(base, reason="同名通道为明场。")
    if plan["availability"][index][channel] or plan["availability"][index][plan["locator"]]:
        return dict(base, reason="首帧参考通道或定位通道缺测。")
    rows = frame["objects"]
    contours = region_signal.PreviewContours(rows, frame.get("neighbourOutlines", ()), plan, SIDE)
    if not _targets(contours):
        return dict(base, reason="首帧无实测轮廓。")
    raw = data.plane(plan["scene"], source.z, plan["times"][index], channel)
    result = (
        frozen
        if frozen and frozen.get("ok") and frozen.get("channelName") == name
        else calibrate(raw, contours, None, "frame")
    )
    if not result["ok"]:
        base["groupReason"] = result["reason"]
        base["groupExamined"] = result["examined"]
        result = calibrate(raw, contours, None, "reference")
    if result["ok"]:
        base.update(audit({}, result["widths"], result))
        # Keep just one measured radial trace per field. This is a snapshot
        # of the original calibration, including after manual contour edits.
        if result.get("profile"):
            base["profile"] = result["profile"]
    else:
        base.update(reason=result["reason"], examined=result["examined"])
    if preview:
        base["coverage"] = coverage(
            raw, contours, {o[0]: o for o in rows}, channel, base["widths"], adaptive=adaptive
        )
    return base


def profile_fields(project, key, channel, fallback, adaptive, *, progress=None):
    from guvstudio.imaging.sources import source_data
    from guvstudio.measurement.region_policy import normalize
    from guvstudio.project.originals import _attach, _restore_plan

    selected = next((f for f in project.fields if f["key"] == key), None)
    if selected is None or selected.get("brightfield") == channel:
        raise ValueError("请选择当前视野的荧光参考通道。")
    name = next((c["name"] for c in selected["channels"] if c["id"] == channel), "")
    policy = normalize(dict(channelName=name, adaptive=adaptive))
    if not policy["channelName"]:
        raise ValueError("请为逐视野分界选择一个已命名通道。")
    sources = _attach(project, None)
    inputs = dict(zip(dict.fromkeys(f["file"] for f in project.fields), sources, strict=True))
    fields = {}
    for index, f in enumerate(project.fields, 1):
        if progress:
            progress(index, len(project.fields), f["label"])
        plan = _restore_plan(project, f, inputs[f["file"]], lambda: None, verify_indices=[0])
        fields[f["key"]] = field_reference(
            plan,
            source_data(plan["source"]),
            0,
            f["frames"][0],
            policy["channelName"],
            fallback,
            preview=True,
            adaptive=adaptive,
            frozen=(f.get("regionFluorescence") or {}).get("calibration"),
        )
    count = sum(s["ok"] for s in fields.values())
    return dict(
        ok=bool(count),
        scope="fields",
        field=key,
        channelName=policy["channelName"],
        channel=channel,
        study=project.study["study"],
        widths=list(fallback),
        regionPolicy=policy,
        fields=fields,
        accepted=count,
        examined=len(fields),
        reason="" if count else "各视野首帧都没有可信膜峰，保留原方案。",
    )
