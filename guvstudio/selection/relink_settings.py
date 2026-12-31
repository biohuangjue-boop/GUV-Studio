"""User controls and portable audit for joining observed track fragments."""

import csv
import math

DEFAULTS = dict(enabled=True, max_gap=2, max_shift=0.6, max_size_change=0.25, min_similarity=0.75)
BOUNDS = dict(max_gap=(0, 12), max_shift=(0.1, 1.5), max_size_change=(0.05, 0.8), min_similarity=(0.4, 0.98))


def normalize(value=None, *, legacy=False):
    result = dict(DEFAULTS, enabled=not legacy)
    if value is None:
        return result
    if not isinstance(value, dict) or value.keys() - result.keys() - {"same_id_gap"}:
        raise ValueError("断轨接回设置包含无法识别的参数")
    result.update(value)
    if "same_id_gap" in result and (type(result["same_id_gap"]) is not int or result["same_id_gap"] not in (6, 12, 90)):
        raise ValueError("同号补找可选延长到 6、12 或 90 帧，跟随接回力度时请省略此项")
    if type(result["enabled"]) is not bool or type(result["max_gap"]) is not int:
        raise ValueError("请检查断轨接回开关和允许缺测的整数帧数")
    for name, (lower, upper) in BOUNDS.items():
        number = result[name]
        if type(number) not in (int, float) or not lower <= number <= upper or not math.isfinite(number):
            raise ValueError(f"接回参数 {name} 需要在 {lower:g}–{upper:g} 范围内")
    return result


def write_audit(root, fields, settings):
    from guvstudio.core.geometry import fixed_guv_id

    with (root / "results" / "断轨接回记录.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        out = csv.writer(handle)
        out.writerow(
            [
                "视野编号",
                "原GUV编号",
                "片段GUV编号",
                "片段实测原始帧",
                "缺测帧数",
                "位移/半径",
                "相对尺寸差",
                "原图相似度",
                "已接回",
                "判定原因",
                "启用断轨接回",
                "允许缺测帧数",
                "位移上限/半径",
                "相对尺寸差上限",
                "原图相似度下限",
                "当前设置下片段最终GUV编号",
                "最终编号身份",
                "接回算法",
                "候选判定方法",
                "一对一分配代价",
                "排除此连接时总代价增加",
            ]
        )
        for field in fields:
            key = field["key"]
            audit = field["relinkAudit"]
            engine = "二阶段一对一（兼容原有唯一连接）" if audit["version"] == 2 else "原有唯一连接"
            if audit.get("algorithm") in ("gap_lap_temporal_v2", "gap_lap_local_rim_v3", "gap_lap_resolved_v4"):
                engine = "一对一分配与跨帧原图边界复核"
            for p in audit["proposals"]:
                reasons = []
                if p.get("blocked"):
                    reasons.append(p.get("blockedLabel") or p["blocked"])
                elif not settings["enabled"]:
                    reasons.append("接回已关闭")
                else:
                    for metric, limit, label in [
                        ("gap", "max_gap", "缺测帧数超过上限"),
                        ("shift", "max_shift", "位移超过上限"),
                        ("sizeChange", "max_size_change", "尺寸差超过上限"),
                        ("similarity", "min_similarity", "原图相似度低于下限"),
                    ]:
                        if (
                            p[metric] < settings[limit]
                            if metric == "similarity"
                            else p[metric] > settings[limit]
                        ):
                            reasons.append(label)
                source = (p.get("sourceIds") or [p["fragment"]])[0]
                target = p.get("savedTarget", p["old"] if p["accepted"] else source)
                method = {
                    "classic_unique": "原有唯一候选",
                    "assignment": "全局一对一",
                    "verified_bridge": "局部运动与原图边界复核",
                }.get(p.get("certification"), "原有唯一候选" if audit["version"] == 1 else "候选证据核查")
                evidence = p.get("temporalEvidence")
                if evidence:
                    ts = evidence["frames"]
                    windows = evidence.get("windows") or [ts]
                    spans = "、".join(f"{w[0]}–{w[-1]}" for w in windows)
                    method += f" · 原图圆边界重合度 · 通道 {evidence['channel'] + 1} · 第 {spans} 帧"
                out.writerow(
                    [
                        key,
                        fixed_guv_id(key, p["old"]),
                        fixed_guv_id(key, p["fragment"]),
                        ",".join(map(str, p["frames"])),
                        p["gap"],
                        p["shift"],
                        p["sizeChange"],
                        p["similarity"],
                        int(p["accepted"]),
                        "、".join(reasons) or "通过",
                        int(settings["enabled"]),
                        *[settings[k] for k in BOUNDS],
                        fixed_guv_id(key, abs(target)),
                        "身份明确" if target > 0 else "身份待定",
                        engine,
                        method,
                        p.get("assignmentCost"),
                        p.get("alternativeMargin"),
                    ]
                )
