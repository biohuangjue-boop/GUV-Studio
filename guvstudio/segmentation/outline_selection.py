"""Compare compatible 2-D contour measurements on the enrollment image."""

from time import perf_counter

import numpy as np

from guvstudio.segmentation.boundary import STRATEGIES, refine_objects


def _radial_extent(outline, xy, scale):
    points = (outline["poly"] - xy) * scale
    angles = np.arctan2(points[:, 1], points[:, 0])
    return np.interp(np.arange(32) * 2 * np.pi / 32, angles, np.linalg.norm(points, axis=1), period=2 * np.pi)


def choose_outline(raw, cohort, source, cancel):
    started = perf_counter()
    # A bounded, deterministic sample spanning the size range of the enrolled IDs.
    ordered = sorted(cohort, key=lambda o: o["r"])
    indices = np.linspace(0, len(ordered) - 1, min(24, len(ordered)), dtype=int)
    sample = [ordered[i] for i in indices]
    native = max(raw.shape)
    scale = native / 976
    modes = {}
    membrane = source.membrane is not None
    for name in ("rim", "disk", "edge_circle"):
        tic = perf_counter()
        supported = stable = 0
        evidence = 0.0
        for i, obj in enumerate(sample):
            cancel()
            # A second initialization probes sensitivity to the preliminary outline.
            # Scale both its radius and vertices because the profile fitter uses both.
            factor = 1.06 if i % 2 == 0 else 0.94
            xy = np.array((obj["x"], obj["y"]))
            alternate = {**obj, "r": obj["r"] * factor}
            if obj.get("poly") is not None:
                alternate["poly"] = (xy + factor * (obj["poly"] - xy)).astype("float32")
            first, second = refine_objects(
                raw, [obj, alternate], native, source.pixel_um or 1.0, membrane, strategy=name
            )
            if not first["edge_status"].startswith("原图"):
                continue
            supported += 1
            support = first["edge_support"]
            evidence += 0.35 * support
            if second["edge_status"] != first["edge_status"]:
                continue
            # Compare matched angular sections of the physical boundary. This
            # catches edge switching even when two outlines enclose a similar area.
            distances = _radial_extent(first, xy, scale)
            deviation = np.quantile(np.abs(distances - _radial_extent(second, xy, scale)), 0.8)
            if deviation <= max(1.0, 0.08 * np.median(distances)):
                stable += 1
                evidence += 0.65 * min(support, second["edge_support"])
        modes[name] = dict(
            candidates=len(cohort),
            checked=len(sample),
            supported=supported,
            stable=stable,
            score=round(100 * evidence / max(1, len(sample)), 3),
            seconds=round(perf_counter() - tic, 4),
        )

    # Among similarly supported definitions prefer the physical membrane peak
    # for a membrane marker, or the filled-disk outer edge for a lumen marker.
    order = ("rim", "disk", "edge_circle") if membrane else ("disk", "rim", "edge_circle")
    best = max(v["score"] for v in modes.values())
    if best:
        selected = next(k for k in order if modes[k]["score"] > 0 and modes[k]["score"] >= best - 3)
        m = modes[selected]
        reason = (
            f"{STRATEGIES[selected]}：抽查 {len(sample)} 个，{m['supported']} 个原图轮廓合格，"
            f"{m['stable']} 个在改变初始半径后仍取得一致边缘。"
        )
        if len(sample) < 5 or m["stable"] * 2 < len(sample):
            reason += "可重复的边界证据有限，建议查看入组帧叠图。"
    else:
        selected = "auto"
        reason = "入组帧没有足够的原图边缘证据，沿用自适应原图轮廓，建议复核。"
    return selected, dict(
        selected=selected, modes=modes, reason=reason, total_seconds=round(perf_counter() - started, 4)
    )
