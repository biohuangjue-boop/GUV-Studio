"""Contracts between the launch form, review planner and analysis stages.

A request describes the job. ReuseState contains existing evidence only. Mutable
lists and caches for the current run belong to one Execution in this process.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Literal

from guvstudio.core.models import Options, Source
from guvstudio.core.runtime import StageLog
from guvstudio.selection.ranking_rule import Rule
from guvstudio.tracking.track_relink import CURRENT_RELINK_VERSION

if TYPE_CHECKING:
    from guvstudio.project.candidate_catalog import Catalog
    from guvstudio.review.reuse import SavedMeasurements
    from guvstudio.selection.postselection import Project


@dataclass(frozen=True, kw_only=True)
class Selection:
    """The requested analysis sample, independent of detector coverage."""

    ranges: dict | None = None
    clear_only: bool = False
    clear_strictness: str = "standard"
    stability: str = "off"
    cohort: dict | None = None
    top_n: Rule = None
    quality: dict | None = None


@dataclass(frozen=True, kw_only=True)
class ReuseState:
    """Only evidence tied to the original data may be replayed."""

    detector_ranges: dict | None = None
    calibration_prior: dict | None = None
    field_calibrations: dict | None = None
    reuse_calibration: bool = True
    verified_locators: dict | None = None
    catalog_parent: "Project | None" = None
    saved_fields: "SavedMeasurements | None" = None
    region_policy: dict | None = None


@dataclass(frozen=True, kw_only=True)
class Preview:
    """Callbacks and a bounded window for in-memory previews."""

    result: Callable | None = None
    candidate_pool: Callable | None = None
    plan: dict | None = None


@dataclass(frozen=True, kw_only=True)
class RunRequest:
    mode: Literal["manual", "full", "smart", "review"] = "manual"
    selection: Selection = field(default_factory=Selection)
    reuse: ReuseState = field(default_factory=ReuseState)
    preview: Preview = field(default_factory=Preview)
    strategy: dict | None = None
    compare: bool = False
    relink: dict | None = None
    relink_version: int = CURRENT_RELINK_VERSION
    local_recovery: bool = True
    fresh_search: bool = False

    def __post_init__(self):
        if self.mode not in ("manual", "full", "smart", "review"):
            raise ValueError("无法识别运行模式。")
        if self.preview.plan is not None and self.preview.result is None:
            raise ValueError("局部预览不能作为全量项目保存。")
        if self.fresh_search and (not self.review or self.reuse.catalog_parent is None or self.live):
            raise ValueError("原图补检需要已有的完整复核项目。")
        if self.fresh_search and self.reuse.saved_fields is not None:
            raise ValueError("补检时需要核对当前视野，不能直接沿用整份测量。")

    @property
    def review(self):
        return self.mode == "review"

    @property
    def live(self):
        return self.preview.result is not None

    @property
    def full_project(self):
        return self.mode != "manual"


@dataclass(kw_only=True)
class Execution:
    """Run-scoped resources and outputs. Worker processes receive frame inputs only."""

    request: RunRequest
    options: Options
    sources: list[Source]
    stage: Path
    project_name: str
    timer: StageLog
    progress: Callable
    cancel: Callable
    total: int
    field_count: int
    workers: int
    preflight_capture: Callable | None = None
    catalog: "Catalog | None" = None
    calibration_bank: dict = field(default_factory=dict)
    done: int = 0
    measured: int = 0
    fields: list = field(default_factory=list)
    summaries: list = field(default_factory=list)
    channel_summaries: list = field(default_factory=list)
    comparisons: dict = field(default_factory=dict)
    review_rows: list = field(default_factory=list)

    @property
    def is_open(self):
        return self.options.cohort_mode == "all_frames"

    @property
    def reuse_across_fields(self):
        return self.request.review and self.request.reuse.reuse_calibration and not self.options.frame_limit
