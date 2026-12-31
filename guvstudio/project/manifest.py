"""On-disk project identity and lightweight discovery without reading image or track arrays."""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from guvstudio import __version__

MANIFEST = "分析参数.json"
STUDY = "data/study.js"
REVIEW = "单球原图与轨迹.html"
TRIAL = "GUV预览.html"
REPORT = "正式统计/index.html"
STAGES = {
    "trial": "试跑",
    "review": "待复核",
    "confirmed": "已确认",
    "full": "全量项目",
    "advanced": "高级分析",
    "legacy": "旧版项目",
    "partial": "文件不全",
}
ENTRY_FILES = frozenset(
    {
        "index.html",
        REVIEW,
        TRIAL,
        "智能分析结果.html",
        "入选复核.html",
        MANIFEST,
        "参数与追踪复核.html",
        "候选与版本.html",
        "study.js",
        "智能分析记录.json",
    }
)
SECTIONS = frozenset({"正式统计", "data", "results", "figures", "frames"})


def project_location(value):
    """Resolve a project root or one of its entry points, retaining a requested report."""
    folder = Path(value).expanduser()
    if folder.name in ENTRY_FILES and not folder.is_dir():
        folder = folder.parent
    # A valid project can itself be called data or results.
    if (folder / STUDY).is_file():
        return folder, False
    if folder.name in SECTIONS and (folder.parent / STUDY).is_file():
        return folder.parent, folder.name == "正式统计"
    return folder, False


def read_manifest(root):
    value = json.loads((Path(root) / MANIFEST).read_text("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("项目参数格式无效。")
    return value


def saved_simple_config(root):
    try:
        config = read_manifest(root).get("simple_analysis")
        return config if isinstance(config, dict) else None
    except (OSError, ValueError):
        return None


def saved_settings(path):
    """Confirmed copies retain the original study ID even after a directory rename."""
    path = Path(path)
    manifest = read_manifest(path)
    config = manifest["simple_analysis"]
    study = (manifest.get("project_info") or {}).get("study") or (config.get("confirmedFrom") or {}).get(
        "study"
    )
    if not study:
        # Earlier projects stored this identity in the audit file.
        try:
            audit = json.loads((path / "智能分析记录.json").read_text("utf-8-sig"))
            study = audit.get("study")
        except (AttributeError, OSError, ValueError):
            pass
    return dict(study=study or path.name, simpleAnalysis=config, smartAnalysis=manifest["smart_analysis"])


def write_manifest(root, study, metadata):
    """Publish one provenance record in the staging directory for every project state."""
    cfg = study.get("simpleAnalysis") or {}
    fields = study["fields"]
    stage = cfg.get("stage") or ("full" if study.get("fullProject") else "advanced")
    parent = (cfg.get("confirmedFrom") or {}).get("study") or cfg.get("reusedFrom")
    header = dict(
        schema=1,
        appVersion=__version__,
        study=study["study"],
        stage=stage,
        created=datetime.now().astimezone().isoformat(timespec="seconds"),
        frameCounts=[len(f["frames"]) for f in fields],
        observations=sum(sum(o is not None for o in fr["objects"]) for f in fields for fr in f["frames"]),
    )
    if parent:
        header["derivedFrom"] = parent
    metadata = dict(metadata, project_info=header)
    # A per-field diagnostic, independent of the final selection. Refresh it
    # from the saved observations rather than inheriting another run's audit.
    audits = {
        f["key"]: ring for f in fields
        if (ring := (f.get("localRecovery") or {}).get("ringGap")) and ring.get("arcs")
    }
    if audits:
        metadata["gap_recovery_fields"] = audits
    else:
        metadata.pop("gap_recovery_fields", None)
    if cfg.get("regionPolicy"):
        metadata["region_fields"] = {f["key"]: f["regionFluorescence"] for f in fields}
    else:
        metadata.pop("region_fields", None)
    if cfg:
        metadata.update(simple_analysis=cfg, smart_analysis=study["smartAnalysis"])
    (Path(root) / MANIFEST).write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8"
    )


@dataclass(frozen=True)
class ProjectSummary:
    root: Path
    stage: str
    sources: tuple[str, ...]
    fields: int
    frames: int | None
    observations: int | None
    modified: float
    reviewable: bool
    has_report: bool
    issue: str = ""

    @property
    def label(self):
        return STAGES[self.stage]

    @property
    def display_name(self):
        if not self.sources:
            return self.root.name
        return self.sources[0] if len(self.sources) == 1 else f"{self.sources[0]} 等 {len(self.sources)} 份"

    def matches(self, query="", stage=""):
        if stage and self.stage != stage:
            return False
        dates = datetime.fromtimestamp(self.modified).strftime("%Y%m%d %Y-%m-%d")
        haystack = " ".join([self.root.name, self.label, dates, *self.sources]).casefold()
        return all(token in haystack for token in query.strip().casefold().split())


def _total(values, *, allow_zero=True):
    if not values or any(type(x) is not int or x < int(not allow_zero) for x in values):
        return None
    return sum(values)


def inspect_project(root):
    """Read just the summary metadata. Never execute project JS, resolve originals or write caches."""
    root = Path(root)
    if not root.is_dir() or root.name.endswith(".running"):
        return None
    filename = root / MANIFEST
    data = root / STUDY
    if not filename.is_file() and not data.is_file():
        return None
    modified = (filename if filename.is_file() else data).stat().st_mtime
    has_report = (root / REPORT).is_file() and (root / "正式统计/统计设置.json").is_file()
    try:
        manifest = read_manifest(root) if filename.is_file() else {}
        header = manifest.get("project_info") or {}
        config = manifest.get("simple_analysis")
        fields = manifest.get("cohorts") or []
        if not isinstance(fields, list) or not isinstance(header, dict):
            raise ValueError("项目摘要格式无效")
        sources = tuple(Path(s["path"]).name for s in manifest.get("inputs", []) if s.get("path"))
        if isinstance(config, dict):
            stage = config.get("stage") or (
                "trial" if config.get("trialFrames") else "confirmed" if has_report else "review"
            )
        elif manifest.get("full_project"):
            stage = "full"
        elif manifest:
            stage = "advanced"
        else:
            stage = "legacy"
        if stage not in STAGES:
            stage = "legacy"
        counts = header.get("frameCounts") or [len(f.get("frame_methods") or []) for f in fields]
        frames = _total(counts, allow_zero=False)
        observations = header.get("observations")
        if type(observations) is not int or observations < 0:
            observations = _total([(f.get("tracking_summary") or {}).get("located") for f in fields])
        if header.get("created"):
            try:
                modified = datetime.fromisoformat(header["created"]).timestamp()
            except (ValueError, TypeError, OverflowError, OSError):
                pass
        reviewable = isinstance(config, dict) and (root / REVIEW).is_file() and (root / TRIAL).is_file()
        issue = ""
        if not data.is_file():
            issue = "缺少逐帧数据"
        elif stage == "confirmed" and not has_report:
            issue = "正式统计文件不全"
        elif not reviewable and not (root / "index.html").is_file():
            issue = "缺少项目入口"
        return ProjectSummary(
            root,
            "partial" if issue else stage,
            sources,
            len(counts),
            frames,
            observations,
            modified,
            reviewable,
            has_report,
            issue,
        )
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
        return ProjectSummary(root, "partial", (), 0, None, None, modified, False, False, "无法读取项目参数")


def discover(folder, stopped: Callable[[], bool] = lambda: False):
    """List direct children only. A network folder or invalid entry cannot launch a full scan."""
    root = Path(folder).expanduser()
    if not root.is_dir():
        return []
    direct = inspect_project(root)
    if direct is not None:
        return [direct]
    results = []
    for child in root.iterdir():
        if stopped():
            return []
        try:
            if child.name.startswith(".") or child.is_symlink() or child.is_junction():
                continue
            entry = inspect_project(child)
            if entry:
                results.append(entry)
        except OSError:
            continue
    return sorted(results, key=lambda e: (e.modified, e.root.name), reverse=True)
