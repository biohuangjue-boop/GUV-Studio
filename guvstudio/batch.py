"""Headless JSON job interface. No Tk mainloop or GUI startup."""

import json
import traceback
from pathlib import Path

from guvstudio.core.models import Options, Source
from guvstudio.pipeline import runner


def batch(spec):
    payload = json.loads(Path(spec).read_text(encoding="utf-8-sig"))
    log = Path(payload["report"])
    try:
        task = payload.get("task", "analysis")
        if task == "postselect":
            from guvstudio.selection.postselection import SelectionSpec, export_selection, load_project

            project = load_project(payload["project"])
            output = export_selection(
                project,
                SelectionSpec(**payload["selection"]),
                payload["destination"],
                payload.get("field_keys"),
            )
        elif task == "simple_smart":
            from guvstudio.pipeline import smart as simple_smart

            sources = [Source(**s) for s in payload["sources"]]
            output = simple_smart.run(
                sources,
                payload.get("ranges", {}),
                payload["destination"],
                workers=payload.get("workers", Options.workers),
                region_widths=payload.get("regionWidths"),
                clear_only=payload.get("clear_only", True),
                clear_strictness=payload.get("clear_strictness", "standard"),
                stability=payload.get("stability", "balanced"),
                tracking_profile=payload.get("tracking_profile", "recommended"),
                trial_frames=payload.get("trial_frames"),
                strategy=payload.get("strategy"),
                cohort=payload.get("cohort"),
                relink=payload.get("relink"),
                top_n=payload.get("topN"),
                quality=payload.get("quality"),
            )
        elif task == "simple_apply":
            from guvstudio.review.apply import apply

            settings = payload["settings"]
            if not isinstance(settings, dict) or settings.get("action") not in ("trial", "full"):
                raise ValueError("更新复核项目时请选择试跑或全段，确认统计请使用 simple_confirm。")
            output = apply(payload["project"], settings, workers=payload.get("workers"))
        elif task == "simple_confirm":
            from guvstudio.review.apply import apply

            confirmation = {"action": "confirm"}
            for key in ("excludedIds", "includedIds", "excludedObservations", "eventDetection", "selection"):
                if key in payload:
                    confirmation[key] = payload[key]
            output = apply(payload["project"], confirmation)
        elif task == "smart_analysis":
            sources = [Source(**s) for s in payload["sources"]]
            clear_only = payload.get("clear_only", False)
            if not isinstance(clear_only, bool):
                raise ValueError("clear_only 需为布尔值 true 或 false")
            compare = payload.get("review_compare", False)
            if not isinstance(compare, bool):
                raise ValueError("review_compare 需为布尔值 true 或 false")
            from guvstudio.tracking.tracking_profiles import TRACKING_PROFILES

            profile = payload.get("tracking_profile", "recommended")
            if profile not in TRACKING_PROFILES:
                raise ValueError("无法识别追踪预设")
            output = runner.run_smart(
                sources,
                payload.get("ranges", {}),
                payload["destination"],
                clear_only=clear_only,
                workers=payload.get("workers", Options.workers),
                region_widths=payload.get("regionWidths"),
                clear_strictness=payload.get("clear_strictness", "standard"),
                tracking_profile=profile,
                review_compare=compare,
            )
        elif task in ("review_compare", "review_preview"):
            from guvstudio.review import variants as review_variants

            sources = payload.get("sources")
            if sources is not None:
                sources = [Source(**s) for s in sources]
            method = (
                review_variants.build_preview_for_project
                if task == "review_preview"
                else review_variants.build_for_project
            )
            output = method(payload["project"], sources, payload["destination"], custom=payload.get("custom"))
        elif task == "confirmed_stats":
            from guvstudio.reporting.confirmed_stats import finalize

            output = finalize(payload["project"], payload["selections"], payload["destination"])
        elif task in ("analysis", "preflight", "full_project"):
            sources = [Source(**s) for s in payload["sources"]]
            options = Options(**payload["options"])
            if task == "preflight":
                from guvstudio.pipeline import preflight

                index = payload.get("source_number", 1)
                if not 1 <= index <= len(sources):
                    raise ValueError("预检选中的输入数据不存在")
                output = preflight.run(sources[index - 1], options, payload["destination"], index)
            elif task == "full_project":
                output = runner.run_full_project(sources, options, payload["destination"])
            else:
                output = runner.run(sources, options, payload["destination"])
        else:
            raise ValueError(f"无法识别批处理任务 {task!r}，请检查 task 字段。")
        result = {"ok": True, "output": str(output)}
    except Exception:
        result = {"ok": False, "traceback": traceback.format_exc()}
    # A status reader should never see a half-written job response.
    import tempfile

    log.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=log.parent, suffix=".tmp", delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        temp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        temp.replace(log)
    finally:
        temp.unlink(missing_ok=True)
    return 0 if result["ok"] else 1
