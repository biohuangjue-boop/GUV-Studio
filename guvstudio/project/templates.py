"""Application-owned review assets used by the server, project writer and ZIP exporter."""

import json
import shutil
from pathlib import Path

from guvstudio.project.manifest import saved_simple_config

BASE = Path(__file__).resolve().parents[2]
VIEWER = BASE / "viewer"
ICON = BASE / "guv.ico" if (BASE / "guv.ico").is_file() else BASE / "installer" / "guv.ico"

TEMPLATES = {
    name: name
    for name in (
        "GUV预览.html",
        "ui_words.js",
        "review_words.js",
        "ui_locale.js",
        "review_nav.js",
        "workspace_ui.css",
        "Guide.html",
        "simple.css",
        "simple_tools.js",
        "trial_check.js",
        "identity_check.js",
        "strategy_compare.js",
        "strategy_compare.css",
        "simple_preview.js",
        "viewer.js",
        "shape.js",
        "shape.css",
        "acquisition.js",
        "acquisition.css",
        "metric_export.css",
        "metric_export.js",
        "数据简表.html",
        "review_data.js",
        "study_stream.js",
        "viewer.css",
        "postfilter.js",
        "review_marks.js",
        "review_flow.js",
        "relink_review.js",
        "ranking_rule.js",
        "reliable_tracks.js",
        "quality_controls.js",
        "quality_controls.css",
        "stability_review.js",
        "clear_rules.js",
        "参数与追踪复核.html",
        "track_compare.css",
        "track_compare.js",
        "筛选后导出.html",
        "阅读说明.md",
        "使用说明.html",
        "给AI的说明.md",
        "GUV-Agent-Quickstart.md",
        "追踪与尺寸测量方法.html",
    )
}
TEMPLATES["单球原图与轨迹.html"] = "index.html"
for name in (
    "review_workspace.js",
    "review_workspace.css",
    "入选复核.html",
    "control_help.js",
    "control_help.css",
    "size_events.js",
    "event_review.js",
    "motion_review.js",
    "motion_review.css",
    "roster_actions.js",
    "selection_review.js",
    "selection_review.css",
    "selection_model.js",
    "region_preview.js",
    "membrane_profile.css",
    "window_preview.js",
    "contour_editor.js",
    "contour_editor.css",
    "experiment_template.js",
    "experiment_template.css",
    "experiment_review.js",
    "experiment_review.css",
):
    TEMPLATES[name] = name


def _uses_simple_viewer(root):
    return saved_simple_config(root) is not None


def install_current_templates(root, marks=None):
    for name, source in TEMPLATES.items():
        shutil.copy2(VIEWER / source, root / name)
    if marks:
        from guvstudio.project.marks import SNAPSHOT_NAME

        (root / SNAPSHOT_NAME).write_text(json.dumps(marks, ensure_ascii=False, allow_nan=False), "utf8")
        script = root / "review_marks.js"
        prelude = (
            "window.GUV_SHARED_REVIEW="
            + json.dumps(marks, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
            + ";\n"
        )
        script.write_bytes(prelude.encode("ascii") + script.read_bytes())
