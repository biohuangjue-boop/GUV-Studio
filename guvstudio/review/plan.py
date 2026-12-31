"""Dependencies for desktop changes, web previews and project updates.

This module classifies requested work without reading the original images, writing
the project, or touching a UI. Only the executor validates full object-ID lists.
"""

import json
from dataclasses import dataclass
from types import SimpleNamespace

from guvstudio.measurement import region_policy, region_signal
from guvstudio.pipeline.smart_overrides import normalize as normalize_strategy
from guvstudio.review.reuse import same_links
from guvstudio.selection.best_tracks import validate_limit
from guvstudio.selection.clear_rules import saved as saved_clarity
from guvstudio.selection.clear_rules import validate as validate_clarity
from guvstudio.selection.cohort import normalize as normalize_cohort
from guvstudio.selection.quality import from_config as saved_quality
from guvstudio.selection.relink_settings import normalize as normalize_relink
from guvstudio.selection.track_control import bracket_enabled, saved_stability, validate_stability

# UI terms double as the change record in each derived project.
PARAMETERS = {
    "ranges": "直径范围",
    "clearOnly": "清晰单球",
    "clearStrictness": "单球筛选力度",
    "stability": "轨迹稳定性",
    "topN": "优选方式与数值",
    "quality": "质量标准",
    "cohort": "统计范围",
    "trackingFit": "追踪匹配",
    "relink": "断轨接回",
    "regionWidths": "膜区宽度与间隔",
    "regionPolicy": "逐视野分界与小球自适应",
    "trialFrames": "计算范围",
    "workers": "进程上限",
    "searchMissing": "原图补找",
    "includedIds": "手动加入",
    "excludedIds": "手动移除",
    "excludedObservations": "单帧排除",
    "detection_policy": "找球策略",
    "candidate_mode": "候选方法",
    "sensitivity": "灵敏度",
    "segmentation_strategy": "分割方法",
    "area_boundary": "面积边界",
    "center_method": "圆心",
    "core": "荧光核心半径",
    "keyframes": "校准关键帧",
    "smart_bridge": "智能接回",
    "drift_tracking": "漂移追踪",
    "split_detection": "分裂检测",
}
DETECT = {"detection_policy", "candidate_mode", "sensitivity", "keyframes", "segmentation_strategy"}
MEASURE = {"area_boundary", "center_method", "core"}


def bracket_required(field, links):
    """The optional two-end image search uses circular evidence only."""
    return field.get("candidateMode") != "free_outline" and bracket_enabled(links)


def same_associations(field, old, new):
    if new == old:
        return True
    if field.get("candidateMode") != "free_outline" and field.get("localRecovery") is not None:
        from guvstudio.tracking.ring_gap import gap_limit, search_limit

        saved_ring = field["localRecovery"].get("ringGap", {})
        if search_limit(old) != search_limit(new):
            return False
        if saved_ring.get("arcs", {}).get("missing"):
            from guvstudio.tracking.arc_recovery import limits

            if limits(old) != limits(new):
                return False
        if saved_ring.get("maxGap", 0) != gap_limit(new):
            return False
    return bool((field.get("bracketRecovery") or {}).get("enabled")) == bracket_required(
        field, new
    ) and same_links(field, old, new)


def _same_profile(field, fit):
    report = field["trackingProfile"]
    chosen = (report.get("recommended") or report["selected"]) if fit == "recommended" else fit
    return chosen == report["selected"]


@dataclass(frozen=True)
class UpdatePlan:
    kind: str
    label: str
    reason: str
    changed: tuple
    settings: dict
    reusable: frozenset
    total: int
    rebuild_scope: bool
    same_window: bool
    same_cohort: bool
    same_strategy: bool
    same_regions: bool

    def describe(self):
        return dict(
            kind=self.kind,
            label=self.label,
            reason=self.reason,
            rawRequired=self.kind not in ("filter", "split"),
            changed=list(self.changed),
            totalFields=self.total,
            reusableFields=len(self.reusable),
        )


def compact_project(project):
    """Keep evidence needed for planning, without retaining image/measurement arrays."""
    fields = []
    for f in project.fields:
        item = {
            k: f[k]
            for k in (
                "key",
                "spatialUnit",
                "trackingProfile",
                "candidateMode",
                "bracketRecovery",
                "localRecovery",
                "regionFluorescence",
                "relinkAudit",
            )
            if k in f
        }
        item["frames"] = [dict(sourceFrame=fr["sourceFrame"]) for fr in f["frames"]]
        if "motionAudit" in f:
            item["motionAudit"] = {"version": 1}
        audit = item.get("relinkAudit")
        if audit:
            keys = ("blocked", "gap", "shift", "sizeChange", "similarity", "accepted")
            item["relinkAudit"] = dict(
                settings=audit.get("settings"),
                version=audit.get("version"),
                proposals=[{k: prop[k] for k in keys if k in prop} for prop in audit["proposals"]],
            )
        fields.append(item)
    return SimpleNamespace(
        fields=fields,
        study={k: project.study.get(k) for k in ("simpleAnalysis", "smartAnalysis", "previewOnly")},
    )


def save_context(path, study):
    """Optional plan index. Applying a change always reads the authoritative study."""
    view = compact_project(SimpleNamespace(study=study, fields=study["fields"]))
    info = path.stat()
    doc = dict(version=1, size=info.st_size, modified=info.st_mtime_ns, fields=view.fields, study=view.study)
    path.with_name("review_context.json").write_text(
        json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False), "utf8"
    )


def read_context(root):
    from guvstudio.selection.postselection import load_project

    path = root / "data/study.js"
    index = path.with_name("review_context.json")
    try:
        info = path.stat()
        if index.stat().st_size < 32 * 1024**2:
            doc = json.loads(index.read_bytes())
            if (doc["version"], doc["size"], doc["modified"]) == (1, info.st_size, info.st_mtime_ns):
                return SimpleNamespace(fields=doc["fields"], study=doc["study"])
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return compact_project(load_project(root))


def plan_update(project, settings, check=lambda: None, *, workers=None):
    from guvstudio.core.models import Options, validate_workers
    from guvstudio.review.settings import validate_update

    raw = validate_update(settings)
    if raw["action"] == "confirm":
        raise ValueError("确认统计使用单独的名单校验。")
    study = project.study
    original = study.get("simpleAnalysis")
    if not original:
        raise ValueError("请选择智能分析生成的项目。")
    smart = study["smartAnalysis"]
    n = raw["trialFrames"]
    if set(raw["ranges"]) != {f["spatialUnit"] for f in project.fields}:
        raise ValueError("各视野的直径范围与项目单位不符")
    preview = bool(study.get("previewOnly"))
    search = raw.get("searchMissing", False)
    if search and (preview or n is not None):
        raise ValueError("请从完整复核中运行原图补找")
    saved = normalize_cohort(original.get("cohort"))
    requested = normalize_cohort(raw.get("cohort", saved))
    if preview and requested["mode"] != "all" and requested["mode"] == saved["mode"]:
        unseen = saved["frames"].keys() - {f["key"] for f in project.fields}
        requested["frames"] = {**{k: saved["frames"][k] for k in unseen}, **requested["frames"]}
    rebuild = requested != saved and "forward" in (requested["mode"], saved["mode"])
    cohort = normalize_cohort(requested, None if preview or rebuild else project.fields, allow_extra=preview)
    before = normalize_strategy(original.get("strategy"))
    strategy = normalize_strategy(raw.get("strategy", before))
    diff = {k for k in before.keys() | strategy.keys() if before.get(k) != strategy.get(k)}
    old_links = normalize_relink(original.get("relink"), legacy="relink" not in original)
    links = normalize_relink(raw.get("relink", old_links))
    old_widths = region_signal.normalize(original.get("regionWidths"))
    widths = region_signal.normalize(raw.get("regionWidths", old_widths))
    missing = raw.get("measureRegions") is True and any(
        not f.get("regionFluorescence") for f in project.fields
    )
    old_policy = region_policy.normalize(original.get("regionPolicy"))
    same_regions = not missing and widths == old_widths and raw.get("regionPolicy", old_policy) == old_policy
    base = dict(
        ranges=smart["ranges"],
        clearOnly=smart["clearOnly"],
        clearStrictness=saved_clarity(study),
        trackingFit=original.get("trackingFit", "recommended"),
        cohort=saved,
        relink=old_links,
        topN=original.get("topN"),
        quality=saved_quality(original),
        stability=saved_stability(study),
        regionWidths=list(old_widths),
        regionPolicy=old_policy,
        workers=original.get("workers", Options.workers),
        trialFrames=original.get("trialFrames"),
        searchMissing=False,
    )
    for k in ("includedIds", "excludedIds", "excludedObservations"):
        if k in raw:
            base[k] = original.get(k, {})
    current = dict(base)
    current.update(raw)
    current.update(
        cohort=cohort,
        strategy=strategy,
        relink=links,
        regionWidths=list(widths),
        workers=validate_workers(current["workers"] if workers is None else workers),
        topN=validate_limit(current["topN"]),
        clearStrictness=validate_clarity(current["clearStrictness"]),
        stability=validate_stability(current["stability"]),
    )
    changed = {k for k, v in base.items() if current[k] != v} | diff
    if missing:
        changed.add("regionWidths")
    # A changed trial anchor may move the preview outside the saved timeline.
    window = (not preview and n is None) or (
        preview
        and n is not None
        and n == original.get("trialFrames")
        and saved == cohort
        and "keyframes" not in diff
    )
    same_strategy = not (diff - {"split_detection"})
    reusable = set()
    if window and not rebuild and not search and same_strategy:
        for field in project.fields:
            check()
            if _same_profile(field, current["trackingFit"]) and same_associations(field, old_links, links):
                reusable.add(field["key"])
    total = len(project.fields)
    if search:
        kind, label, reason = "search", "原图补找", "核对候选库和原图，重新检查遗漏并更新轨迹。"
    elif not window:
        kind, label, reason = (
            "extend",
            "运行全段" if n is None else "更新试跑窗口",
            "检查原图来源和已有候选，补算本次范围并重新关联编号。",
        )
    elif diff & DETECT:
        kind, label, reason = "detect", "更新找球结果", "核对校准和定位通道，重新检测受影响的候选及后续轨迹。"
    elif rebuild:
        kind, label, reason = "track", "重新建立编号", "追踪起点变化，需要核对定位通道与候选，重新关联。"
    elif diff & MEASURE:
        kind, label, reason = "measure", "更新原图实测", "尽量复用校准和候选，核对关联并更新尺寸与荧光。"
    elif "drift_tracking" in diff:
        kind, label, reason = "track", "更新追踪", "沿用可用的检测结果，重新核对轨迹编号。"
    elif len(reusable) < total:
        kind, label, reason = "track", "更新追踪", "按新条件核对候选、编号及实测。"
    elif not same_regions:
        kind, label, reason = (
            "regions",
            "更新膜区和内部",
            "沿用编号与轮廓，优先恢复匹配的分区记录，必要时从原图重测。",
        )
    elif "split_detection" in diff:
        kind, label = "split", "更新分裂候选"
        reason = (
            "沿用编号与轮廓，有膜通道时读取局部原图核对。"
            if strategy.get("split_detection")
            else "移除分裂候选，编号与测量值不变。"
        )
    else:
        kind, label, reason = "filter", "沿用逐球实测", "使用已保存的编号和测量值，无需读取原图。"
    if kind not in ("filter", "regions", "split") and (not same_regions or saved != cohort):
        reusable.clear()
    return UpdatePlan(
        kind,
        label,
        reason,
        tuple(v for k, v in PARAMETERS.items() if k in changed),
        current,
        frozenset(reusable),
        total,
        rebuild,
        window,
        saved == cohort,
        same_strategy,
        same_regions,
    )
