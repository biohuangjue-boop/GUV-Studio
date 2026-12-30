"""Public analysis inputs and limits. Field names are part of the on-disk project format."""

from dataclasses import dataclass

from guvstudio.core.geometry import REFERENCE_DIAMETER
from guvstudio.measurement import region_signal
from guvstudio.segmentation.boundary import AREA_BOUNDARIES, STRATEGIES
from guvstudio.segmentation.centers import CENTER_METHODS
from guvstudio.segmentation.segment import CANDIDATE_MODES


MAX_WORKERS = 32


@dataclass(frozen=True)
class Source:
    path: str
    egfp: int
    membrane: int | None
    z: int
    pixel_um: float | None
    channels: tuple[int, ...] | None = None
    files: tuple[str, ...] | None = None
    locator_override: int | None = None
    locator_channel: int | None = None
    brightfield: int | None = None
    record_id: str | None = None


@dataclass(frozen=True)
class Options:
    samples: int = 70
    diameter: float = 3.0
    sensitivity: float = 1.0
    core: float = 0.53
    workers: int = 10
    frame_limit: int = 0
    scene_limit: int = 0
    interval: float = 0.0
    fit_membrane: bool = True
    csv_samples: int = 60
    csv_diameter: float = REFERENCE_DIAMETER
    csv_group: int = 1
    start_frame: int = 1
    sample_seed: int = 0
    detection_policy: str = "balanced"
    candidate_mode: str = "hybrid"
    verified_tracking: bool = False
    auto_review: bool = True
    review_change_pct: float = 20.0
    segmentation_strategy: str = "auto"
    center_method: str = "circle"
    scale_tracking: bool = False
    local_tracking: bool = True
    sequence_tracking: bool = True
    area_boundary: str = "follow"
    multiscale_base: str | None = None
    enroll_all: bool = False
    cohort_mode: str = "forward"
    size_filter: bool = False
    diameter_min: float = 3.0
    diameter_max: float = 0.0
    smart_analysis: bool = False
    tracking_profile: str = "legacy"
    smart_bridge: bool = True
    pin_multiscale_base: bool = False
    region_widths: tuple = region_signal.DEFAULT

    def validate(self):
        region_signal.normalize(self.region_widths)
        from guvstudio.tracking.tracking_profiles import TRACKING_PROFILES

        if self.tracking_profile not in TRACKING_PROFILES or type(self.smart_bridge) is not bool:
            raise ValueError("请选择有效追踪参数和回连开关")
        if self.cohort_mode not in ("forward", "reference", "all_frames"):
            raise ValueError("未知的队列模式")
        if self.size_filter:
            from guvstudio.selection.diameter_preview import validate_range

            validate_range(self.diameter_min, self.diameter_max)
        if not 1 <= self.review_change_pct <= 200:
            raise ValueError("直径变化复核阈值需在 1–200% 之间")
        for value, choices, name in [
            (self.candidate_mode, CANDIDATE_MODES, "找球方法"),
            (self.area_boundary, AREA_BOUNDARIES, "面积边界"),
            (self.segmentation_strategy, STRATEGIES, "边界策略"),
            (self.center_method, CENTER_METHODS, "圆心方法"),
        ]:
            if value not in choices:
                raise ValueError(f"未知的{name} {value!r}")
        validate_workers(self.workers)
        ranges = [
            ("每帧样本数", self.samples, 1, 500),
            ("最小直径", self.diameter, 0.1, 8192),
            ("检测灵敏度", self.sensitivity, 0.65, 1.5),
            ("核心半径比例", self.core, 0.15, 0.80),
            ("最多帧", self.frame_limit, 0, 10000),
            ("最多视野", self.scene_limit, 0, 1000),
            ("间隔分钟", self.interval, 0, 1e6),
            ("参考 CSV 每帧行数", self.csv_samples, 0, 500),
            ("参考 CSV 圆形直径", self.csv_diameter, 0.1, 250),
            ("参考 CSV Group", self.csv_group, 1, 99999),
            ("入组帧", self.start_frame, 1, 10**7),
            ("随机种子", self.sample_seed, 0, 2**32 - 1),
        ]
        for name, value, low, high in ranges:
            if not low <= value <= high:
                raise ValueError(f"{name}需在 {low}–{high} 之间")


def validate_workers(value):
    if type(value) is not int or not 1 <= value <= MAX_WORKERS:
        raise ValueError(f"并行进程数请输入 1–{MAX_WORKERS} 的整数")
    return value


class Cancelled(Exception):
    pass
