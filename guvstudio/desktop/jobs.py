"""The same settings snapshot drives launch labels, trial handoff and review."""

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

from guvstudio.project.manifest import saved_settings as saved_settings
from guvstudio.selection.quality import normalize as quality_profile
from guvstudio.selection.ranking_rule import Rule


@dataclass(frozen=True)
class RunSettings:
    inputs: tuple
    destination: Path
    strategy: dict
    fit: str
    cohort: dict
    relink: dict
    clear: bool
    strictness: str
    stability: str
    ranges: dict
    top_n: Rule
    regions: tuple
    quality: dict = field(default_factory=quality_profile)

    def payload(self, trial_count=None):
        """Parameters accepted by simple_review_apply.apply."""
        return dict(
            action="trial" if trial_count is not None else "full",
            trialFrames=trial_count,
            trackingFit=self.fit,
            ranges={k: list(v) for k, v in self.ranges.items()},
            clearOnly=self.clear,
            clearStrictness=self.strictness,
            stability=self.stability,
            topN=self.top_n,
            quality=quality_profile(self.quality),
            regionWidths=list(self.regions),
            strategy=self.strategy,
            relink=self.relink,
            cohort=self.cohort,
        )

    def query(self, field, source_frame, workers, trial_count=None):
        """Serialize the launch snapshot for the interactive web page."""

        def encoded(value):
            return json.dumps(value, separators=(",", ":"))

        lo, hi = self.ranges[field["spatialUnit"]]
        values = dict(
            field=field["key"],
            frame=source_frame,
            lo=lo,
            hi=hi,
            ranges=encoded(self.ranges),
            clear=int(self.clear),
            clearStrictness=self.strictness,
            stability=self.stability,
            regionWidths=encoded(self.regions),
            fit=self.fit,
            topN=encoded(self.top_n) if isinstance(self.top_n, dict) else self.top_n or 0,
            quality=encoded(self.quality),
            strategy=encoded(self.strategy),
            relink=encoded(self.relink),
            cohort=encoded(self.cohort),
            workers=workers,
        )
        if trial_count is not None:
            values["trialFrames"] = trial_count
        return values

    def with_web_draft(self, draft):
        """Use the review API's validation. A browser cannot change inputs or output paths."""
        from guvstudio.review.settings import validate_update

        if not draft:
            return self
        params = validate_update({**self.payload(), **draft, "action": "full", "trialFrames": None})
        if set(params["ranges"]) != set(self.ranges):
            raise ValueError("试跑页与当前数据的直径单位不一致。")
        return replace(
            self,
            strategy=params["strategy"],
            fit=params["trackingFit"],
            cohort=params["cohort"],
            relink=params["relink"],
            clear=params["clearOnly"],
            strictness=params["clearStrictness"],
            stability=params["stability"],
            ranges={unit: tuple(values) for unit, values in params["ranges"].items()},
            top_n=params["topN"],
            quality=params["quality"],
            regions=tuple(params["regionWidths"]),
        )

    def same_context(self, previous):
        return bool(previous and self.inputs == previous.inputs and self.destination == previous.destination)

    def _changed_keys(self, previous):
        """Compare the same normalized values the review API will receive, without opening the study."""
        if not self.same_context(previous):
            return set()
        current, saved = self.payload(), previous.payload()
        current.update(current.pop("strategy"))
        saved.update(saved.pop("strategy"))
        return {k for k in current.keys() | saved.keys() if current.get(k) != saved.get(k)}

    @staticmethod
    def _labels(keys):
        from guvstudio.review.plan import PARAMETERS

        return tuple(label for key, label in PARAMETERS.items() if key in keys)

    def changed(self, previous):
        return self._labels(self._changed_keys(previous))

    def update_action(self, previous):
        """Estimate work from the recipe alone. The worker checks actual per-field reuse."""
        from guvstudio.review.plan import DETECT, MEASURE

        if not self.same_context(previous):
            return "运行全段并复核", "保留所有检出结果，复核后生成正式统计"
        keys = self._changed_keys(previous)
        if not keys:
            return "继续复核", "已保存全段结果"
        rebuild = "cohort" in keys and "forward" in (self.cohort["mode"], previous.cohort["mode"])
        if keys & (DETECT - {"segmentation_strategy"}):
            title, scope = "重新找球并复核", "重查检测、追踪和实测"
        elif "segmentation_strategy" in keys:
            title, scope = "重新分割并复核", "核对校准，更新分割、追踪和实测"
        elif rebuild:
            title, scope = "重新建号并复核", "按新起点重新追踪"
        elif keys & MEASURE:
            title, scope = "重测尺寸与荧光", "核对追踪并重测尺寸和荧光"
        elif "drift_tracking" in keys:
            title, scope = "更新追踪", "重新核对编号，单球统计可能变化"
        elif keys & {"smart_bridge", "trackingFit", "relink"}:
            title, scope = "核对追踪并复核", "核对编号，必要时重新追踪"
        elif "regionWidths" in keys:
            title, scope = "更新膜区与内部荧光", "沿用轮廓，更新膜区和内部荧光"
        elif "split_detection" in keys:
            title = "更新分裂候选"
            scope = (
                "沿用编号，有膜通道时核对局部原图"
                if self.strategy.get("split_detection")
                else "沿用编号，新版本不标记疑似分裂"
            )
        else:
            title, scope = "仅更新筛选", "沿用编号和实测，打开复核"
        return title, "、".join(self._labels(keys)) + " · 预计" + scope


def resolved_cohort(mode, per_field, anchor, scene_counts):
    if mode == "all":
        return {"mode": "all", "frames": {}}
    if per_field:
        return {"mode": mode, "frames": dict(per_field)}
    if type(anchor) is not int or not 1 <= anchor <= 10_000_000:
        raise ValueError("请输入从 1 开始的原始帧号。")
    return dict(
        mode=mode,
        frames={f"{n:02}_{i:02}": anchor for n, total in enumerate(scene_counts, 1) for i in range(total)},
    )


def run_snapshot(snapshot, *, workers, count, existing, trial_project, parent_path, progress, stopped):
    """Update the selected project if possible. A trial seed is eligible only for a full run."""
    from guvstudio.core.models import Cancelled

    if stopped():
        raise Cancelled("已取消任务")
    if existing is not None:
        from guvstudio.review.apply import apply

        return apply(existing, snapshot.payload(count), progress, stopped, workers=workers)
    from guvstudio.pipeline.request import ReuseState
    from guvstudio.pipeline.smart import run, saved_relink_version
    from guvstudio.selection.postselection import load_project
    from guvstudio.tracking.track_relink import CURRENT_RELINK_VERSION

    parent = None
    if parent_path:
        if trial_project and trial_project.root == parent_path:
            parent = trial_project
        else:
            progress(0, 1, "核对已保存的候选轮廓")
            parent = load_project(parent_path)
    if stopped():
        raise Cancelled("已取消任务")
    version = saved_relink_version(trial_project.study) if trial_project else CURRENT_RELINK_VERSION
    return run(
        [src for _, src in snapshot.inputs],
        snapshot.ranges,
        snapshot.destination,
        progress,
        stopped,
        workers=workers,
        clear_only=snapshot.clear,
        clear_strictness=snapshot.strictness,
        tracking_profile=snapshot.fit,
        trial_frames=count,
        region_widths=snapshot.regions,
        strategy=snapshot.strategy,
        cohort=snapshot.cohort,
        relink=snapshot.relink,
        top_n=snapshot.top_n,
        quality=snapshot.quality,
        stability=snapshot.stability,
        relink_version=version,
        trial_project=trial_project if count is None else None,
        reuse=ReuseState(catalog_parent=parent),
    )
