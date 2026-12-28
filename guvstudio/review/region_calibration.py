"""One-off calibration on raw reference signal, deliberately independent of selection and tracking."""

from collections import Counter
from math import ceil, floor, isfinite
from statistics import median

from guvstudio.measurement import region_signal

MAX_TARGETS = 24


def _targets(contours):
    # A deterministic, evenly spaced sample in native observation order. No
    # enrichment by peak brightness, diameter, stability or ranking.
    ids = sorted(key for key, i in contours.index.items() if contours.objects[i][1]["poly"] is not None)
    if len(ids) <= MAX_TARGETS:
        return ids
    return [ids[round(i * (len(ids) - 1) / (MAX_TARGETS - 1))] for i in range(MAX_TARGETS)]


def _usable(contours, key, widths):
    aperture = contours.aperture(key, widths)
    return not isinstance(aperture, str) and all(not m[2] for m in aperture[1][:2])


def _middle(proposals):
    return [floor(2 * median(p["widths"][i] for p in proposals) + 0.5) / 2 for i in range(3)]


def calibrate(raw, contours, track, mode):
    from guvstudio.measurement.membrane_profile import infer

    ids = [track] if mode == "single" else _targets(contours)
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
