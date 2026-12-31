"""Refine enrolled vesicle contours against unscaled pixels of the locating channel."""

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter

from guvstudio.segmentation.edge_circle import refine_edge

AREA_BOUNDARIES = {
    "follow": "跟随所选轮廓策略",
    "inner_rim": "膜亮带内缘",
    "rim": "膜亮带中心（膜峰）",
    "disk": "外侧强度边缘",
}


STRATEGIES = {
    "free_outline": "原图闭合轮廓",
    "auto_select": "自动优选（固定轮廓方法）",
    "best_circle": "最佳拟合圆（直径与面积）",
    "profile": "时序核对膜峰与轮廓",
    "temporal": "时序锁定边缘",
    "edge_circle": "原图边缘＋圆形约束",
    "auto": "自适应原图轮廓",
    "rim": "膜亮带峰位",
    "inner_rim": "膜亮带内缘",
    "disk": "外侧强度梯度",
    "legacy": "初始检测轮廓（估计）",
}
STRATEGY_DESCRIPTIONS = {
    "free_outline": "保留原图中独立闭合的膜带内侧或梯度轮廓，直接计算二维面积。",
    "auto_select": "在入组帧的同一批囊泡上比较膜峰、外侧梯度和圆形约束边缘，按可重复性与覆盖选一种测量二维轮廓。",
    "best_circle": "在原图膜峰或梯度点上拟合圆，按 2r 和 πr² 统计并显示紫色圆。独立合格的实测轮廓另报截面积和等效直径。",
    "profile": "沿用同一编号的膜峰或亮盘边缘。局部轮廓明显偏移时，从上次轮廓附近重新测量原图。",
    "temporal": "沿用同一球上次可靠边缘的明暗方向，从近期半径附近搜索当前原图。入组预览显示首帧测量。",
    "edge_circle": "在圆附近寻找方向一致的原图梯度，允许向外变亮或变暗。用实测轮廓计算大小。亮环可能取内缘或外缘。",
    "auto": "指定定位膜通道时优先沿清晰的膜亮带取峰位，其余情况沿向外变暗的边缘测量。",
    "rim": "适合亮环。逐角度定位亮带中心，两侧都有变暗证据时才接受膜峰。",
    "inner_rim": "测量亮环所围的内侧截面积。在有双侧变暗证据的亮带内侧寻找向外变亮的梯度；证据不足则该帧尺寸留空。",
    "disk": "适合内部较亮的囊泡。沿向外变暗最快的位置描边；亮环图像测到的是亮带外侧。",
    "legacy": "直接保留低分辨率检测轮廓，供比较初始分割的尺寸估计。",
}


def _longest_gap(valid):
    indices = np.flatnonzero(valid)
    if not indices.size:
        return len(valid)
    return int(np.max(np.diff(np.r_[indices, indices[0] + len(valid)])) - 1)


def _refine(raw, obj, native_scale, unit_per_pixel, membrane, strategy):
    result = {**obj, "edge_status": "粗轮廓待复核", "edge_support": 0.0}
    center = (np.array([obj["x"], obj["y"]]) + 0.5) * native_scale - 0.5
    radius = obj["r"] * native_scale
    if radius < 3.5:
        return result
    count = int(np.clip(np.ceil(2 * np.pi * radius / 2), 64, 240))
    theta = np.arange(count) * 2 * np.pi / count
    directions = np.column_stack((np.cos(theta), np.sin(theta)))
    prior = np.full(count, radius)
    if obj.get("poly") is not None:
        vectors = (np.asarray(obj["poly"]) - [obj["x"], obj["y"]]) * native_scale
        angles = np.arctan2(vectors[:, 1], vectors[:, 0])
        prior = np.interp(theta, angles, np.linalg.norm(vectors, axis=1), period=2 * np.pi)
    # Search locally around the tracked outline. Wider searches readily lock onto adjacent vesicles.
    band = float(np.clip(0.20 * radius + native_scale, 2.5, max(10.0, 3.5 * native_scale)))
    step = 0.5
    half_width = int(np.ceil(band / step))
    margin = int(np.clip(np.round(0.11 * radius / step), 4, 10))
    offsets = step * np.arange(-half_width - margin, half_width + margin + 1)
    distances = prior[:, None] + offsets
    xx = center[0] + directions[:, 0, None] * distances
    yy = center[1] + directions[:, 1, None] * distances
    extent = np.array([raw.shape[1], raw.shape[0]])
    lower = np.maximum(0, np.floor([xx.min(), yy.min()]).astype(int) - 4)
    upper = np.minimum(extent, np.ceil([xx.max(), yy.max()]).astype(int) + 5)
    if np.any(upper <= lower):
        return result
    patch = raw[lower[1] : upper[1], lower[0] : upper[0]].astype("float32")
    smooth = cv2.GaussianBlur(patch, (0, 0), 0.9)
    profiles = cv2.remap(
        smooth,
        (xx - lower[0]).astype("float32"),
        (yy - lower[1]).astype("float32"),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    middle = profiles[:, margin:-margin]
    distances = distances[:, margin:-margin]
    # Use the robust magnitude of the local high-frequency residual as a noise
    # scale. Retain a floor for nearly uniform and quantized data.
    residual = patch - smooth
    noise = max(1.0, float(np.median(abs(residual - np.median(residual)))) * 0.85)
    center_offsets = offsets[margin:-margin]

    # Choose the landmark for the entire object, so adjacent rays do not switch
    # between a membrane peak and the flank of that same fluorescent band.
    row = np.arange(count)
    use_peak = False
    if strategy in ("rim", "inner_rim") or (strategy == "auto" and membrane):
        ridge = np.minimum(middle - profiles[:, : -2 * margin], middle - profiles[:, 2 * margin :])
        ridge_index = np.argmax(ridge - 1.5 * noise * (center_offsets / band) ** 2, axis=1)
        ridge_support = ridge[row, ridge_index] > 3.5 * noise
        ridge_fraction = float(ridge_support.mean())
        use_peak = ridge_fraction >= 0.65 and _longest_gap(ridge_support) < 0.25 * count
        if strategy in ("rim", "inner_rim") and not use_peak:
            result["edge_support"] = round(ridge_fraction, 4)
            return result
    if strategy == "inner_rim":
        delta = 2
        rising = profiles[:, margin + delta : -margin + delta] - profiles[:, margin - delta : -margin - delta]
        inside = center_offsets[None, :] < center_offsets[ridge_index, None]
        score = np.where(inside & ridge_support[:, None], rising, 0.0)
    elif use_peak:
        # Both shoulders must be darker than the candidate membrane peak.
        score = ridge
    else:
        delta = 2
        score = profiles[:, margin - delta : -margin - delta] - profiles[:, margin + delta : -margin + delta]

    # Work in noise units so a bright neighbour cannot dominate more than a few rays.
    score = np.maximum(score / noise, 0.0)
    angular_sigma = np.clip(count / (2 * np.pi * radius), 0.55, 1.6)
    evidence = gaussian_filter1d(np.minimum(score, 14), angular_sigma, axis=0, mode="wrap")
    bias = 2.2 * (center_offsets / band) ** 2
    index = np.argmax(evidence - bias, axis=1)
    rough = median_filter(center_offsets[index], size=7, mode="wrap")
    rough = gaussian_filter1d(rough, 1.3, mode="wrap")
    objective = evidence - bias - 0.65 * np.abs(center_offsets[None, :] - rough[:, None])
    index = np.argmax(objective, axis=1)
    valid = (
        (index > 0)
        & (index < objective.shape[1] - 1)
        & (score[row, index] >= 2.4)
        & (evidence[row, index] >= 2.8)
    )
    # Localize an intensity maximum or gradient maximum by a 3-point parabolic fit.
    # Use the uncapped response here: clipping was only for robust candidate selection.
    values = gaussian_filter1d(score, angular_sigma, axis=0, mode="wrap")
    # On a strong broad edge the capped response can be flat over several samples.
    # Refine within 1.5 native pixels of the robust candidate using its true amplitude.
    nearby = np.clip(index[:, None] + np.arange(-3, 4), 0, score.shape[1] - 1)
    local = nearby[row, np.argmax(values[row[:, None], nearby], axis=1)]
    j = np.clip(local, 1, score.shape[1] - 2)
    left, top, right = values[row, j - 1], values[row, j], values[row, j + 1]
    denom = 2 * top - left - right
    sub = np.divide(0.5 * (right - left), denom, out=np.zeros_like(top), where=denom > 1e-6).clip(-0.5, 0.5)
    radial = distances[row, j] + step * sub
    valid &= (local == j) & (radial > 1) & (np.abs(radial - prior - rough) < max(2.5, 0.6 * band))
    points = center + radial[:, None] * directions
    valid &= np.all((points >= 1) & (points < extent - 1), axis=1)
    support = float(np.mean(valid))
    result["edge_support"] = round(support, 4)
    if support < 0.70 or _longest_gap(valid) > count / 6:
        return result
    # Bridge only short, bracketed unsupported arcs using the displacement from
    # the existing outline; long gaps have already failed the coverage test.
    offset = np.interp(theta, theta[valid], (radial - prior)[valid], period=2 * np.pi)
    radial = prior + gaussian_filter1d(median_filter(offset, size=3, mode="wrap"), angular_sigma, mode="wrap")
    points = center + radial[:, None] * directions
    if np.any((points < 1) | (points >= extent - 1)):
        return result
    area = cv2.contourArea(points.astype("float32"))
    equivalent_radius = np.sqrt(area / np.pi)
    if not 0.75 * radius <= equivalent_radius <= 1.3 * radius:
        return result
    result.update(
        poly=((points + 0.5) / native_scale - 0.5).astype("float32"),
        r=equivalent_radius / native_scale,
        area=area * unit_per_pixel**2,
        d=2 * equivalent_radius * unit_per_pixel,
        edge_status=(
            "原图膜亮带内缘" if strategy == "inner_rim" else "原图膜峰" if use_peak else "原图强度边缘"
        ),
    )
    return result


def refine_objects(raw, objects, native_size, unit_per_pixel, membrane, preview_size=976, strategy="auto"):
    """Apply the requested contour strategy and retain input order and preview coordinates."""
    if strategy not in STRATEGIES or strategy == "auto_select":
        raise ValueError(f"未知分割策略 {strategy!r}，可用选项为 {', '.join(STRATEGIES)}")
    if strategy == "legacy":
        return [{**obj, "edge_status": "检测轮廓估计", "edge_support": None} for obj in objects]
    if strategy == "free_outline":
        return [
            dict(obj, edge_status=obj["freeOutline"], edge_support=obj["freeOutlineSupport"])
            if "freeOutline" in obj
            else _refine(raw, obj, native_size / preview_size, unit_per_pixel, membrane, "auto")
            for obj in objects
        ]
    if strategy == "disk" and any("freeOutline" in obj for obj in objects):
        # An explicit outer boundary on a closed shape follows local surface
        # normals. A radial search from a single center can cut across a rod.
        from guvstudio.segmentation.outer_edge import measure_closed

        return measure_closed(raw, objects, native_size / preview_size, unit_per_pixel, membrane)
    if strategy == "edge_circle":
        return [refine_edge(raw, obj, native_size / preview_size, unit_per_pixel) for obj in objects]
    if strategy == "inner_rim":
        measured = []
        for obj in objects:
            peak = _refine(raw, obj, native_size / preview_size, unit_per_pixel, membrane, "rim")
            if peak["edge_status"].startswith("原图"):
                inner = _refine(raw, peak, native_size / preview_size, unit_per_pixel, membrane, "inner_rim")
                if inner["edge_status"].startswith("原图") and inner["area"] < peak["area"]:
                    measured.append(inner)
                    continue
            measured.append({**obj, "edge_status": "膜亮带内缘证据不足", "edge_support": 0.0})
        return measured
    if strategy == "temporal":
        from guvstudio.tracking.temporal import stable_outline

        return [stable_outline(raw, obj, native_size / preview_size, unit_per_pixel)[0] for obj in objects]
    if strategy == "best_circle":
        from guvstudio.segmentation.circle_size import best_circle

        return [
            best_circle(raw, obj, native_size / preview_size, unit_per_pixel, membrane) for obj in objects
        ]
    if strategy == "profile":
        from guvstudio.tracking.temporal import profile_outline

        return [
            profile_outline(raw, obj, native_size / preview_size, unit_per_pixel, membrane)[0]
            for obj in objects
        ]
    scale = native_size / preview_size
    results = [_refine(raw, obj, scale, unit_per_pixel, membrane, strategy) for obj in objects]
    if strategy == "disk":
        # An independently observed arc localizes an object, not its final area.
        # Require agreement of two fresh outer-edge fits if raw delineation fails.
        for i, obj in enumerate(results):
            if (obj.get("recovery_evidence") or {}).get("arcVersion") and obj["edge_status"] == "粗轮廓待复核":
                from guvstudio.segmentation.boundary_retry import retry

                results[i] = retry(raw, obj, obj["r"], scale, unit_per_pixel) or obj
    return results
