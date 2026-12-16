"""The same settings snapshot drives launch labels, trial handoff and review."""

import json
from dataclasses import dataclass
from pathlib import Path

from guvstudio.project.manifest import saved_settings as saved_settings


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
    top_n: int | None
    regions: tuple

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
            topN=self.top_n or 0,
            strategy=encoded(self.strategy),
            relink=encoded(self.relink),
            cohort=encoded(self.cohort),
            workers=workers,
        )
        if trial_count is not None:
            values["trialFrames"] = trial_count
        return values

    def same_context(self, previous):
        return bool(previous and self.inputs == previous.inputs and self.destination == previous.destination)

    def changed(self, previous):
        """Describe what changed without claiming that cached evidence is reusable."""
        if not self.same_context(previous):
            return ()
        labels = []
        if self.strategy != previous.strategy:
            labels.append("检测与测量")
        if self.fit != previous.fit or self.relink != previous.relink:
            labels.append("追踪")
        if self.cohort != previous.cohort:
            labels.append("统计范围")
        if self.regions != previous.regions:
            labels.append("膜区")
        if self.ranges != previous.ranges:
            labels.append("直径")
        if self.clear != previous.clear or self.strictness != previous.strictness:
            labels.append("清晰度")
        if self.stability != previous.stability:
            labels.append("稳定性")
        if self.top_n != previous.top_n:
            labels.append("优选数")
        return tuple(labels)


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
        stability=snapshot.stability,
        relink_version=version,
        trial_project=trial_project if count is None else None,
        reuse=ReuseState(catalog_parent=parent),
    )
