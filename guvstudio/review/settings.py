"""Immutable input contract for all review clients."""

import math

from guvstudio.pipeline.smart_overrides import normalize as normalize_strategy
from guvstudio.selection.cohort import normalize as normalize_cohort

LIVE_FILTERS = {"cohort", "clearOnly", "clearStrictness", "stability", "topN", "ranges"}


def review_filters(raw):
    if not isinstance(raw, dict) or set(raw) - {"relink", "quality"} != LIVE_FILTERS:
        raise ValueError("即时筛选参数不完整或包含需要重测的参数。")
    checked = validate_update(dict(raw, action="full", trialFrames=None, trackingFit="recommended"))
    return {k: checked[k] for k in raw}


def validate_update(raw):
    lists = {"includedIds", "excludedIds", "excludedObservations"}
    if isinstance(raw, dict) and raw.get("action") == "contour":
        from guvstudio.review.contour_preview import validate_batch

        edit = raw.get("contour")
        validate_batch(edit)
        remaining = {k: v for k, v in raw.items() if k != "contour"}
        validate_update(dict(remaining, action="confirm"))
        return raw
    if (
        isinstance(raw, dict)
        and raw.get("action") == "confirm"
        and not set(raw) - {"action", "eventDetection", "selection", "shapeMode"} - lists
    ):
        if "selection" in raw:
            review_filters(raw["selection"])
        if "shapeMode" in raw and raw["shapeMode"] not in ("off", "basic", "cluster"):
            raise ValueError("形状统计请选择关闭、基础或形态分类。")
        if "eventDetection" in raw:
            from guvstudio.reporting.size_events import settings

            settings(raw["eventDetection"])
        if any(not isinstance(raw[k], dict) for k in lists.intersection(raw)):
            raise ValueError("请按视野提供加入和移除名单")
        return raw
    keys = {"ranges", "clearOnly", "trackingFit", "trialFrames", "action"}
    if (
        not isinstance(raw, dict)
        or keys - set(raw)
        or set(raw)
        - keys
        - lists
        - {
            "cohort",
            "strategy",
            "relink",
            "topN",
            "quality",
            "clearStrictness",
            "stability",
            "searchMissing",
            "regionWidths",
            "regionPolicy",
            "measureRegions",
            "workers",
        }
    ):
        raise ValueError("请提供大小范围、形态、追踪程度及试跑设置")
    if any(raw["action"] != "full" or not isinstance(raw[k], dict) for k in lists.intersection(raw)):
        raise ValueError("请按视野提供全段加入和移除名单")
    if (
        raw["trackingFit"] not in ("recommended", "conservative", "adaptive", "legacy")
        or type(raw["clearOnly"]) is not bool
    ):
        raise ValueError("形态或追踪匹配程度无效")
    if raw["action"] not in ("trial", "full"):
        raise ValueError("请选择试跑或全量分析")
    if "measureRegions" in raw and (type(raw["measureRegions"]) is not bool or raw["action"] != "full"):
        raise ValueError("请在完整复核页应用膜区参数。")
    if "searchMissing" in raw and (type(raw["searchMissing"]) is not bool or raw["action"] != "full"):
        raise ValueError("原图补找适用于全段复核")
    frames = raw["trialFrames"]
    if raw["action"] == "trial" and (type(frames) is not int or not 3 <= frames <= 10):
        raise ValueError("试跑帧数须为 3 至 10 的整数")
    if raw["action"] == "full" and frames is not None:
        raise ValueError("全量分析的试跑帧数应为空")
    ranges = raw["ranges"]
    if not isinstance(ranges, dict) or not ranges or not set(ranges).issubset({"px", "µm"}):
        raise ValueError("请按图像尺寸单位填写直径范围")
    normalized = {}
    for unit, bounds in ranges.items():
        if (
            not isinstance(bounds, list)
            or len(bounds) != 2
            or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in bounds)
        ):
            raise ValueError("直径范围须为两个有限且非负的数值")
        low, high = bounds
        if high and high < low:
            raise ValueError("直径上限小于下限")
        normalized[unit] = [float(low), float(high)]
    value = dict(raw, ranges=normalized)
    if "regionPolicy" in raw:
        from guvstudio.measurement.region_policy import normalize as region_policy

        if raw["regionPolicy"] is None:
            raise ValueError("分界方式无效。")
        value["regionPolicy"] = region_policy(raw["regionPolicy"])
    if "workers" in raw:
        from guvstudio.core.models import validate_workers

        value["workers"] = validate_workers(raw["workers"])
    if "regionWidths" in raw:
        from guvstudio.measurement.region_signal import normalize as validate_widths

        value["regionWidths"] = list(validate_widths(raw["regionWidths"]))
    if "stability" in raw:
        from guvstudio.selection.track_control import validate_stability

        value["stability"] = validate_stability(raw["stability"])
    if "clearStrictness" in raw:
        from guvstudio.selection.clear_rules import validate

        value["clearStrictness"] = validate(raw["clearStrictness"])
    if "quality" in raw:
        from guvstudio.selection.quality import normalize as normalize_quality

        if not isinstance(raw["quality"], dict):
            raise ValueError("质量优选参数无效")
        value["quality"] = normalize_quality(raw["quality"])
    if "topN" in raw:
        from guvstudio.selection.best_tracks import validate_limit

        value["topN"] = validate_limit(raw["topN"])
    if "cohort" in raw:
        value["cohort"] = normalize_cohort(raw["cohort"])
    if "strategy" in raw:
        value["strategy"] = normalize_strategy(raw["strategy"])
    if "relink" in raw:
        from guvstudio.selection.relink_settings import normalize

        if not isinstance(raw["relink"], dict):
            raise ValueError("请检查断轨接回设置")
        value["relink"] = normalize(raw["relink"])
    return value
