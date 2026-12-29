"""Explicit user choices layered on the automatic calibration."""

import math

from guvstudio.segmentation.boundary import AREA_BOUNDARIES, STRATEGIES
from guvstudio.segmentation.centers import CENTER_METHODS
from guvstudio.segmentation.segment import CANDIDATE_MODES

DETECTION_POLICIES = {"balanced": "均衡", "quality": "高质量", "quantity": "尽可能多"}

CHOICES = {
    "detection_policy": DETECTION_POLICIES,
    "candidate_mode": CANDIDATE_MODES,
    "segmentation_strategy": STRATEGIES,
    "area_boundary": AREA_BOUNDARIES,
    "center_method": CENTER_METHODS,
}
RANGES = {"sensitivity": (0.65, 1.5), "core": (0.15, 0.80)}


def clarity_preset(policy, candidate_mode=None):
    """New desktop projects only. A roundness gate would discard the requested rods."""
    enabled = policy != "quantity" and candidate_mode != "free_outline"
    return enabled, "strict" if policy == "quality" else "standard"


def normalize(strategy):
    if strategy is None:
        return {}
    if not isinstance(strategy, dict):
        raise ValueError("高级策略应为参数对象")
    unknown = set(strategy) - CHOICES.keys() - RANGES.keys() - {"keyframes", "smart_bridge", "drift_tracking", "split_detection"}
    if unknown:
        raise ValueError("未知的高级策略字段：" + ", ".join(map(str, unknown)))
    result = {}
    for k, v in strategy.items():
        if v is None or isinstance(v, str) and v == "":
            continue
        if k in CHOICES:
            if not isinstance(v, str) or v not in CHOICES[k]:
                raise ValueError("无效的策略选项：" + k)
            if v == "auto_select" or k == "detection_policy" and v == "balanced":
                continue
        elif k in RANGES:
            lo, hi = RANGES[k]
            if type(v) not in (int, float) or not math.isfinite(v) or not lo <= v <= hi:
                raise ValueError(f"{k} 的可调范围是 {lo:g}–{hi:g}")
        elif k in ("smart_bridge", "drift_tracking", "split_detection"):
            if type(v) is not bool:
                raise ValueError(f"{k} 开关须为布尔值")
            if k != "smart_bridge" and not v:
                continue
        elif k == "keyframes":
            if not isinstance(v, (list, tuple)) or any(type(t) is not int or t < 1 for t in v):
                raise ValueError("校准关键帧须使用从 1 开始的原始帧号")
            v = sorted(set(v))
            if not v:
                continue
        result[k] = v
    return result


def trial_window(timeline, length, anchors):
    """Return consecutive timeline entries containing all required original frame numbers."""
    if not anchors:
        return timeline[:length]
    indices = {t + 1: i for i, t in enumerate(timeline)}
    missing = sorted(set(anchors) - indices.keys())
    if missing:
        raise ValueError("原图中缺少指定原始帧：" + ", ".join(map(str, missing)))
    left, right = min(indices[t] for t in anchors), max(indices[t] for t in anchors)
    if right - left >= length:
        raise ValueError("所选对照帧和关键帧跨度大于试跑帧数，请增加试跑帧数、减少关键帧或直接分析全段。")
    start = max(0, min((left + right - length + 1) // 2, len(timeline) - length))
    return timeline[start : start + length]
