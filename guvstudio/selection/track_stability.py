"""Admit measured rows in supported same-ID time segments before any size or track quota."""

import math

from guvstudio.selection.clear_rules import evaluate as clarity
from guvstudio.selection.clear_rules import validate as validate_clarity
from guvstudio.selection.track_control import validate_stability

RULES = {"trajectory": (2, 1), "cautious": (3, 1), "balanced": (2, 1), "flexible": (2, 2)}
METHOD = {
    "trajectory": "连续两帧合格。启用清晰单球时，也保留同号清晰观测之间最多三帧位置、尺寸和近圆轮廓吻合的弱边缘实测。",
    "off": "关闭稳定筛选，稳定标记沿用相邻帧同号的原统计口径。",
    "cautious": "同一明确编号在至少三个连续原始帧有合格实测。",
    "balanced": "同一明确编号在至少两个连续原始帧有合格实测。",
    "flexible": "同一明确编号至少两次合格实测，相邻合格观测间最多空过一个原始帧。",
}
REASONS = {
    "track_support": "同号两侧支持 · 原图弱边缘实测",
    "stable": "稳定段内实测",
    "off": "未启用稳定筛选",
    "single_frame": "仅一帧，保留实测，稳定性无法判断",
    "short_segment": "同编号合格连续观测不足",
    "provisional": "身份待定",
    "invalid_geometry": "缺少有效中心或检测直径",
    "shape": "未通过当前清晰单球判定",
    "missing_edge": "缺少有效原图边缘覆盖与缺口证据",
}


def signed_numbers(field):
    entries = field.get("openIdentity") or []
    pending = {e["id"] for e in entries if e.get("provisional")}
    numbers = {e["id"]: e["number"] for e in entries if "number" in e}
    rows = []
    for fr in field["frames"]:
        frame = []
        for o in fr["objects"]:
            n = numbers.get(o[0])
            if n is None:
                n = int(o[0].rsplit("_G", 1)[-1])
            frame.append(-n if o[0] in pending or o[8] == "身份待定" else n)
        rows.append(frame)
    return rows


def _finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def unowned_recovery(o, provisional):
    return provisional and len(o) > 9 and "原图局部补找" in (o[9] or "")


def _reason(o, n, clear_only, level):
    if type(n) is not int or n <= 0:
        return "provisional"
    if len(o) <= 23 or not _finite(o[1]) or not _finite(o[2]) or not _finite(o[23]) or o[23] <= 0:
        return "invalid_geometry"
    q = o[24] if len(o) > 24 and isinstance(o[24], dict) else {}
    if clear_only and not clarity(q, level)["keep"]:
        return "shape"
    coverage = q.get("edgeCoverage")
    gap = q.get("gapFraction")
    if not _finite(coverage) or not 0 < coverage <= 1 or not _finite(gap) or not 0 <= gap < 1:
        return "missing_edge"
    return "short_segment"


def evaluate(
    field,
    stability="off",
    *,
    clear_only=True,
    clear_strictness="standard",
    id_frames=None,
    check=lambda: None,
):
    validate_stability(stability)
    validate_clarity(clear_strictness)
    frames = field["frames"]
    assessable = len(frames) > 1
    if stability == "off":
        reasons = [["off"] * len(fr["objects"]) for fr in frames]
        if field.get("localRecovery", {}).get("added"):
            ids = signed_numbers(field) if id_frames is None else id_frames
            for fr, signed, row in zip(frames, ids, reasons, strict=True):
                for i, (o, n) in enumerate(zip(fr["objects"], signed, strict=True)):
                    if unowned_recovery(o, n <= 0):
                        row[i] = "provisional"
        return dict(
            mode=stability,
            assessable=assessable,
            kept=[[i for i, c in enumerate(row) if c == "off"] for row in reasons],
            reasons=reasons,
        )
    ids = signed_numbers(field) if id_frames is None else id_frames
    minimum, step = RULES[stability]
    runs = {}
    reasons = []
    prior = None

    def admit(run):
        if len(run) >= minimum:
            for _, j, i in run:
                reasons[j][i] = "stable"

    for j, (fr, signed) in enumerate(zip(frames, ids, strict=True)):
        check()
        t = fr["sourceFrame"]
        if type(t) is not int or (prior is not None and t <= prior):
            raise ValueError("原始帧号须为递增整数")
        prior = t
        row = []
        seen = set()
        reasons.append(row)
        for i, (o, n) in enumerate(zip(fr["objects"], signed, strict=True)):
            reason = _reason(o, n, clear_only, clear_strictness)
            if type(n) is int and n != 0:
                if abs(n) in seen:
                    raise ValueError("同帧出现重复的追踪编号")
                seen.add(abs(n))
            if reason == "short_segment":
                if not assessable:
                    reason = "single_frame"
                else:
                    run = runs.setdefault(n, [])
                    if run and t - run[-1][0] > step:
                        admit(run)
                        run.clear()
                    run.append((t, j, i))
            row.append(reason)
    for run in runs.values():
        admit(run)
    if stability == "trajectory" and clear_only and assessable:
        from guvstudio.selection.track_support import support

        support(field, ids, reasons, clear_strictness, check)
    return dict(
        mode=stability,
        assessable=assessable,
        reasons=reasons,
        kept=[[i for i, v in enumerate(row) if v in ("stable", "single_frame", "track_support")] for row in reasons],
    )
