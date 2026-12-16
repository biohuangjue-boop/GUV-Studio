import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter

from guvstudio.segmentation.edge_circle import edge_candidates

cv2.setNumThreads(1)
angles = np.linspace(0, 2 * np.pi, 72, endpoint=False, dtype="float32")
ux, uy = np.cos(angles), np.sin(angles)

CANDIDATE_MODES = {
    "free_outline": "按实际轮廓",
    "multiscale": "多尺度找球",
    "auto_select": "自动优选（入组帧比较）",
    "edge_circle": "纯边缘＋圆形约束",
    "hybrid": "霍夫圆与阈值轮廓",
    "hough": "霍夫圆",
    "contour": "阈值轮廓",
}
CANDIDATE_DESCRIPTIONS = {
    "free_outline": "直接寻找定位通道中闭合的亮膜带或梯度边界。等效直径按实测轮廓面积换算。",
    "multiscale": "入组帧选择基准方法，随后每帧在细、粗尺度补找小球和大球，在定位通道原图验证边缘并去重。",
    "auto_select": "在本视野的入组帧比较四种找球方法，按原图证据选定一种，沿用至末帧。",
    "edge_circle": "用梯度提出圆候选，逐角度核对边缘方向和覆盖度。可识别内部较暗的球。此模式按边缘检测逐帧匹配。",
    "hybrid": "合并两种方法提出的候选，按边缘证据筛选并去重。",
    "hough": "从圆弧梯度寻找候选，适合边缘较圆、彼此接触的球。",
    "contour": "用多个亮度阈值提取连通区域，拟合近圆轮廓，适合彼此分离的亮目标。",
}


def proposals(imgs, sensitivity=1.0, membrane=False, candidate_mode="hybrid"):
    if candidate_mode not in CANDIDATE_MODES or candidate_mode in (
        "auto_select",
        "multiscale",
        "free_outline",
    ):
        raise ValueError(f"未知候选检测方法 {candidate_mode!r}，可用选项为 {', '.join(CANDIDATE_MODES)}")
    found = []
    for channel, layer in enumerate(imgs):
        smooth = cv2.GaussianBlur(cv2.resize(layer, (488, 488), interpolation=cv2.INTER_AREA), (0, 0), 1.05)
        if candidate_mode in ("hybrid", "hough"):
            sm = np.clip(45 * np.log1p(smooth / 20), 0, 255).astype("uint8")
            for method, p1, p2 in [(cv2.HOUGH_GRADIENT_ALT, 95, 0.62), (cv2.HOUGH_GRADIENT, 65, 16.5)]:
                threshold = p2 / sensitivity
                if method == cv2.HOUGH_GRADIENT_ALT:
                    threshold = min(0.95, threshold)
                circles = cv2.HoughCircles(
                    sm, method, 1, 5, param1=p1, param2=threshold, minRadius=3, maxRadius=40
                )
                if circles is not None:
                    source = (
                        (2 if channel == 0 and membrane else 1) if method == cv2.HOUGH_GRADIENT_ALT else 0
                    )
                    found.extend((2 * x + 0.5, 2 * y + 0.5, 2 * r, source) for x, y, r in circles[0])
        if channel == len(imgs) - 1 and candidate_mode in ("hybrid", "contour"):
            sample = smooth[::4, ::4]
            if candidate_mode == "contour":
                # Rectangular frames are padded with zero in the working image.
                # Choose separate isointensity levels across the informative range.
                nonzero = sample[sample > 0]
                if not nonzero.size:
                    continue
                low, high = np.percentile(nonzero, [10, 99.5])
                if low == high:
                    low = 0.0
                levels = low + (high - low) * np.array([0.10, 0.25, 0.45])
            else:
                # Keep the established hybrid detector's proposals and ordering.
                levels = np.percentile(sample, 10) * np.array([1.7, 2.6, 4.5])
            for level in levels:
                outlines, _ = cv2.findContours(
                    (smooth > level).astype("uint8"), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
                )
                for outline in outlines:
                    coords = outline[:, 0]
                    inner = coords[np.all((coords > 0) & (coords < 487), axis=1)]
                    if len(inner) < 12 or not 14 < cv2.contourArea(outline) < 5600:
                        continue
                    (x, y), (a, b), _ = cv2.fitEllipse(inner)
                    r = (a + b) / 4
                    if not (0 <= x < 488 and 0 <= y < 488 and 2.5 <= r <= 42 and 0.66 < a / b < 1.5):
                        continue
                    dist = np.hypot(inner[:, 0] - x, inner[:, 1] - y)
                    if np.median(abs(dist - r)) > 0.12 * r:
                        continue
                    found.append((2 * x + 0.5, 2 * y + 0.5, 2 * r, 0.4))
    return found


def evaluate(imgs, proposal, scale, min_diameter=3, sensitivity=1.0, membrane=False):
    x, y, r, alt = proposal
    radii = np.arange(max(2, int(r * 0.72) - 1), int(r * 1.30) + 3, dtype="float32")

    # Look for a filled disk's outer edge or a bright membrane ridge.
    def sample(layer, rs):
        xx = x + rs[:, None] * ux
        yy = y + rs[:, None] * uy
        return cv2.remap(layer, xx, yy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    pad = float(np.clip(r * 0.15, 2.6, 5))
    profiles = []
    for k, layer in enumerate(imgs):
        inn = sample(layer, radii - pad)
        outer = sample(layer, radii + pad)
        if membrane and k == 0:
            mid = sample(layer, radii)
            profiles.append(
                np.maximum(
                    (inn - outer) * 0.7, mid - (np.minimum(inn, outer) * 0.25 + np.maximum(inn, outer) * 0.75)
                )
            )
        else:
            profiles.append(inn - outer)
    evidence = gaussian_filter1d(np.maximum.reduce(profiles), 1.0, axis=1, mode="wrap")
    xx = x + r * ux
    yy = y + r * uy
    visible = (xx >= 2) & (xx <= 973) & (yy >= 2) & (yy <= 973)
    if np.sum(visible) < 24:
        return
    # Penalize unsupported arcs that wander far from a consistent outline.
    radius_scores = np.mean(np.clip(evidence[:, visible], -2, 32), axis=1) - 0.30 * np.abs(radii - r)
    best = float(radii[np.argmax(radius_scores)])
    penalty = 2.4 * np.abs(radii[:, None] - best)
    idx = np.argmax(evidence - penalty, axis=0)
    radial = radii[idx]
    radial = gaussian_filter1d(median_filter(radial, size=5, mode="wrap"), 2.1, mode="wrap")
    idx = np.clip(np.rint(radial - radii[0]).astype(int), 0, len(radii) - 1)
    ev = evidence[idx, np.arange(len(ux))]
    xx = x + radial * ux
    yy = y + radial * uy
    visible = (xx >= 2) & (xx <= 973) & (yy >= 2) & (yy <= 973)
    if visible.sum() < 24:
        return
    levels = ev[visible]
    support = np.mean(levels >= 8)
    strength = np.median(levels)
    if support < min(0.88, 0.67 / sensitivity) or strength < 12 / sensitivity:
        return
    # Require angular coverage on both sides of the center as well.
    sectors = [ev[i : i + 12][visible[i : i + 12]] for i in range(0, 72, 12)]
    bad = sum(np.median(q) < 4 for q in sectors if len(q) >= 5)
    if bad > 1:
        return
    poly = np.stack([xx, yy], axis=-1).astype("float32")
    area = cv2.contourArea(poly)
    diameter = 2 * np.sqrt(area / np.pi) * scale
    if diameter < min_diameter:
        return
    edge = xx.min() < 1 or xx.max() > 974 or yy.min() < 1 or yy.max() > 974
    near = np.abs(radii - best) <= max(1.4, 0.06 * best)
    narrow = evidence[near].max(axis=0)[visible]
    straight_support = np.mean(np.clip(narrow, 0, 60)) / 60
    quality = support * 31 + min(strength, 60) * 0.40 + 6 * alt - 16 * abs(best - r) / max(r, 1) - bad * 4
    quality += 37 * straight_support - 70 * np.mean(abs(radial - best)) / best

    # Examine the interior as well, to eliminate gaps surrounded by nearby outlines.
    def ring(layer, factor):
        return cv2.remap(
            layer,
            (x + factor * (xx - x))[None, :],
            (y + factor * (yy - y))[None, :],
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        ).ravel()[visible]

    filled = False
    ridge = False
    for k, layer in enumerate(imgs):
        mid = ring(layer, 1.0)
        core = 0.5 * (ring(layer, 0.30) + ring(layer, 0.57))
        far = ring(layer, 1.25)
        if np.median(core - far) > 14 and np.mean(core - far > 7) > 0.55:
            filled = True
        if membrane and k == 0:
            rim = np.maximum.reduce([mid, ring(layer, 0.94), ring(layer, 1.06)])
            ridge = np.mean((rim - core > 12) & (rim - far > 12)) > 0.64
    if not (filled or (ridge and quality >= 68)) or (not alt and quality < 52) or quality < 42:
        return
    return dict(
        x=float(x),
        y=float(y),
        r=float(np.sqrt(area / np.pi)),
        area=area * scale**2,
        d=diameter,
        edge=bool(edge),
        poly=poly,
        quality=quality,
    )


def _deduplicate(ordered):
    kept = []
    for obj in ordered:

        def duplicate(k):
            dist = np.hypot(k["x"] - obj["x"], k["y"] - obj["y"])
            return dist < max(
                0.51 * (k["r"] + obj["r"]), max(k["r"], obj["r"]) - 0.21 * min(k["r"], obj["r"])
            )

        if not any(duplicate(k) for k in kept):
            kept.append(obj)
    return sorted(kept, key=lambda k: (k["y"], k["x"]))


def detect_diameter_pools(imgs, scale, floors, sensitivity=1.0, *, membrane=False, candidate_mode="hybrid"):
    # The floor is applied to the measured outline. Hough proposals and the
    # edge fit itself are identical at both floors.
    lowest = min(floors)
    if candidate_mode == "edge_circle":
        items = [obj for layer in imgs for obj in edge_candidates(layer, scale, lowest, sensitivity)]
    else:
        layers = [45 * np.log1p(cv2.GaussianBlur(im, (0, 0), 1.25) / 20) for im in imgs]
        items = [
            evaluate(layers, p, scale, lowest, sensitivity, membrane)
            for p in proposals(imgs, sensitivity, membrane, candidate_mode)
        ]
    ordered = sorted((o for o in items if o is not None), key=lambda o: -o["quality"])
    broad = _deduplicate(ordered)
    if len(floors) == 1:
        return {lowest: broad}
    smallest = min((o["d"] for o in broad), default=np.inf)
    # An excluded proposal can only suppress another object if it was kept.
    # If a kept object falls below a stricter floor, repeat suppression on
    # the original proposals so a larger overlapping ball can still enter.
    return {
        floor: broad if floor <= smallest else _deduplicate(o for o in ordered if o["d"] >= floor)
        for floor in floors
    }


def detect(imgs, scale, min_diameter=3, sensitivity=1.0, *, membrane=False, candidate_mode="hybrid"):
    return detect_diameter_pools(
        imgs, scale, (min_diameter,), sensitivity, membrane=membrane, candidate_mode=candidate_mode
    )[min_diameter]
