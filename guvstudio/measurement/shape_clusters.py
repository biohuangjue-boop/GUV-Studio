"""Exploratory clustering of 2D GUV outlines, independent of selection and tracking.

Fit once to the unfiltered morphometry table, across all frames and fields of
one project. Each observation has equal weight, including repeated tracks.
Cluster names describe geometry only. They do not establish biological type,
exclude segmentation errors or constitute an estimate of classification accuracy.
"""

import math
from collections import Counter

import numpy as np

LABELS = ("近圆型", "杆状型", "异形型", "过渡型", "未分类")
MIN_OBSERVATIONS = 6
MAX_CENTERS = 12
SPLIT_RADIUS = 0.47
DESCRIPTION = (
    "每条有效二维轮廓等权，只用长宽比、圆度和凸实度。用等长宽比的胶囊轮廓作圆度参考，"
    "减少把细长误判为凹陷。按距离自动增加簇，再按簇的中位形态命名。"
    "过渡型包括中间形态、簇间难分或与簇特征不符者。少于 6 条有效轮廓时不分型。"
    "仅作形态探索，低圆度也可能来自分割误差、粘连或边缘噪声。"
)
ASSIGNMENT_NOTES = {
    "missing": "缺少有效轮廓或形状指标，保留未分类。",
    "insufficient": "全项目有效轮廓不足 6 条，保留未分类。",
    "small": "本组只有 1–2 条观测，列为过渡型。",
    "middle": "本组的中位形态不满足三类命名条件，列为过渡型。",
    "border": "此轮廓到两种不同类型的距离接近，列为过渡型。",
    "tail": "此轮廓与所在组的典型形态差异较大，列为过渡型。",
    "group": "按所在组的中位形态命名。",
}


def _capsule(ratio):
    """Circularity of an ideal stadium of width 1 and overall length ratio."""
    return 4 * np.pi * (ratio - 1 + np.pi / 4) / (2 * (ratio - 1) + np.pi) ** 2


def _coordinates(x):
    ar, circ, solid = x.T
    ratio = np.minimum(ar, 6)
    deficit = 1 - circ / _capsule(ratio)
    # Fixed scales avoid stretching minor edge noise in round-only projects.
    return np.column_stack(
        (np.log2(ratio), 2.2 * np.clip(deficit, 0, 0.70), 4.5 * np.minimum(1 - solid, 0.35))
    )


def _distances(points, centers):
    return np.sum((points[:, None, :] - centers) ** 2, axis=2)


def _fit(z):
    """Deterministic radius-limited weighted k-means on a compact grid."""
    bins, inv, weights = np.unique(
        np.rint(z * 12).astype(np.int16), axis=0, return_inverse=True, return_counts=True
    )
    # Round the tiny summation differences from permutations of identical data.
    points = np.column_stack([np.bincount(inv.reshape(-1), weights=v) / weights for v in z.T]).round(10)
    centers = np.array([np.average(points, axis=0, weights=weights)])
    support = max(3, math.ceil(len(z) * 0.004))
    for _ in range(min(MAX_CENTERS, len(bins))):
        for _ in range(40):
            groups = _distances(points, centers).argmin(axis=1)
            updated = np.array(
                [
                    np.average(points[groups == i], axis=0, weights=weights[groups == i])
                    for i in np.unique(groups)
                ]
            )
            stable = updated.shape == centers.shape and np.max(np.abs(updated - centers)) < 1e-8
            centers = updated
            if stable:
                break
        if len(centers) == min(MAX_CENTERS, len(bins)):
            break
        nearest = _distances(points, centers).min(axis=1)
        order = np.argsort(-nearest, kind="stable")
        # Suppress isolated extreme seeds. Stop if fewer than 'support'
        # observations lie outside the current centers' radius.
        seed = order[np.searchsorted(np.cumsum(weights[order]), support)]
        if nearest[seed] < SPLIT_RADIUS**2:
            break
        centers = np.vstack([centers, points[seed]])
    return centers


def _name(median):
    ar, c, s = median
    q = c / _capsule(min(ar, 6))
    if ar <= 1.24 and c >= 0.755 and s >= 0.92:
        return LABELS[0]
    if ar >= 1.60 and s >= 0.88 and q >= 0.68:
        return LABELS[1]
    if s <= 0.885 or q <= 0.59 or (ar >= 1.25 and s <= 0.93 and q < 0.8):
        return LABELS[2]
    return LABELS[3]


def _valid(row):
    if isinstance(row, (str, bytes, dict)):
        return None
    try:
        ar, c, s = map(float, row)
    except (ValueError, TypeError, OverflowError):
        return None
    if math.isfinite(ar) and ar >= 1 and 0 < c <= 1 and 0 < s <= 1:
        return ar, c, s
    return None


def classify(features):
    """Return aligned labels and JSON-ready metadata for [aspect, circularity, solidity]."""
    labels, info, _ = classify_with_evidence(features)
    return labels, info


def classify_with_evidence(features):
    """Explain the existing decision, with 1-based cluster IDs in original row order."""
    parsed = [_valid(row) for row in features]
    indices = [i for i, row in enumerate(parsed) if row is not None]
    labels = [LABELS[-1]] * len(parsed)
    evidence = [(None, "missing" if x is None else "insufficient") for x in parsed]
    info = {
        "method": "自适应簇数加权 K 均值",
        "version": 1,
        "description": DESCRIPTION,
        "features": ["长宽比", "圆度", "凸实度"],
        "status": "ok" if len(indices) >= MIN_OBSERVATIONS else "insufficient",
        "valid_count": len(indices),
        "invalid_count": len(parsed) - len(indices),
        "clusters": [],
        "center_statistic": "簇内原始特征中位数",
        "split_radius": SPLIT_RADIUS,
        "max_centers": MAX_CENTERS,
        "naming_rules": [
            "按簇中位数依次判别。q 为圆度除以同长宽比理想胶囊的圆度，参考长宽比最大取 6。",
            "近圆型要求长宽比 ≤ 1.24、圆度 ≥ 0.755、凸实度 ≥ 0.92。",
            "杆状型要求长宽比 ≥ 1.60、凸实度 ≥ 0.88、q ≥ 0.68。",
            "异形型满足凸实度 ≤ 0.885 或 q ≤ 0.59，或同时具备长宽比 ≥ 1.25、凸实度 ≤ 0.93、q < 0.8。",
            "其他簇、少于 3 条的簇、偏离簇形态或处于不同类型边界的个体列为过渡型。",
            "以上为探索性几何判据，未使用人工金标准校准。",
        ],
    }
    if len(indices) >= MIN_OBSERVATIONS:
        x = np.asarray([parsed[i] for i in indices])
        transformed = _coordinates(x)
        centers = _fit(transformed)
        ds = _distances(transformed, centers)
        ranked = np.argsort(ds, axis=1, kind="stable")
        cluster = ranked[:, 0]
        names = []
        for j in range(len(centers)):
            members = x[cluster == j]
            median = np.median(members, axis=0) if len(members) else None
            label = _name(median) if len(members) >= 3 else LABELS[3]
            names.append(label)
            info["clusters"].append(
                {
                    "id": j + 1,
                    "center": median.round(6).tolist() if median is not None else None,
                    "label": label,
                    "count": len(members),
                }
            )
        # Avoid extending a cluster's name to implausible tails or observations
        # almost equally close to a cluster bearing a different name.
        names = np.asarray(names)
        result = names[cluster]
        ar, c, s = x.T
        q = c / _capsule(np.minimum(ar, 6))
        unsure = (
            ((result == LABELS[0]) & ((ar > 1.28) | (c < 0.72) | (s < 0.915)))
            | ((result == LABELS[1]) & ((ar < 1.55) | (q < 0.63) | (s < 0.87)))
            | ((result == LABELS[2]) & (q > 0.85) & (s > 0.93))
        )
        border = np.zeros(len(indices), dtype=bool)
        if len(centers) > 1:
            second = ranked[:, 1]
            rows = np.arange(len(x))
            border = (ds[rows, cluster] >= 0.8 * ds[rows, second]) & (result != names[second])
            unsure |= border
        result[unsure] = LABELS[3]
        for j, (i, label) in enumerate(zip(indices, result.tolist(), strict=True)):
            labels[i] = label
            chosen = int(cluster[j])
            if border[j]:
                reason = "border"
            elif unsure[j]:
                reason = "tail"
            elif info["clusters"][chosen]["count"] < 3:
                reason = "small"
            elif label == LABELS[3]:
                reason = "middle"
            else:
                reason = "group"
            evidence[i] = (chosen + 1, reason)
        for j, entry in enumerate(info["clusters"]):
            entry["transition_count"] = int(np.sum((cluster == j) & (result == LABELS[3])))
    counts = Counter(labels)
    info["counts"] = {name: counts[name] for name in LABELS}
    return labels, info, evidence
