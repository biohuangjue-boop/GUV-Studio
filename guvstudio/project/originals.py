"""Resolve original inputs and validate the source pixels against saved evidence."""

import json
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from guvstudio.core import models
from guvstudio.imaging import display, planning
from guvstudio.imaging import sources as source_io
from guvstudio.project.registry import _local_record


def _attach(project, sources):
    provenance_file = project.root / "分析参数.json"
    if not provenance_file.is_file():
        raise ValueError("母项目缺少分析参数及来源清单，无法核对原图")
    inputs = json.loads(provenance_file.read_text("utf-8-sig"))["inputs"]
    if sources is None:
        file = _local_record(project.study["study"])
        if not file.is_file():
            raise ValueError("本机没有原图登记，请选择原始文件或按原顺序提供图片序列")
        sources = [models.Source(**s) for s in json.loads(file.read_text("utf8"))]
    if len(sources) != len(inputs):
        raise ValueError("原始数据份数与母项目不一致")
    from guvstudio.records.submission import project_id, require_sources

    record_id = project_id(project.root)
    restored = []
    for metadata, src in zip(inputs, sources, strict=True):
        data = source_io.source_data(src)
        expected = metadata.get("files")
        if expected:
            if [p.name.casefold() for p in data.files] != [Path(name).name.casefold() for name in expected]:
                raise ValueError("图片序列的文件名或帧顺序与母项目不一致")
        elif data.path.name.casefold() != Path(metadata["path"]).name.casefold():
            raise ValueError("原始文件名与母项目不一致")
        restored.append(
            replace(
                src,
                record_id=record_id,
                egfp=metadata["egfp"],
                membrane=metadata["membrane"],
                z=metadata["z"],
                pixel_um=metadata["pixel_um"],
                locator_override=metadata.get("locator_override"),
                locator_channel=metadata.get("locator_channel"),
                brightfield=metadata.get("brightfield"),
            )
        )
    require_sources(restored)
    return restored


def _restore_plan(project, field, source, cancel, limit=0, *, verify_index=None, verify_indices=None):
    data = source_io.source_data(source)
    ordinal = int(field["key"].split("_")[-1])
    scene = data.scenes[ordinal]
    loc = field["locator"]
    if data.scene_name(scene) != field["label"]:
        raise ValueError("视野名称与母项目不一致")
    membrane = source.membrane if source.membrane == loc else None
    source = replace(source, locator_override=loc, membrane=membrane)
    times = [f["sourceFrame"] - 1 for f in field["frames"]]
    channels = [c["id"] for c in field["channels"]]
    first, available = planning.channel_availability(
        data, scene, source, times, list(dict.fromkeys([loc, *channels])), loc
    )
    if [first.width, first.height] != [field["width"], field["height"]]:
        raise ValueError("原始图像尺寸与母项目不一致")
    plan = dict(
        source=source,
        scene=scene,
        key=field["key"],
        file=field["file"],
        label=field["label"],
        times=times,
        size=field["native"],
        width=first.width,
        height=first.height,
        locator=loc,
        channels=channels,
        images=[loc],
        availability=available,
        seed_index=0,
    )
    if "trackingStartFrame" in field:
        plan["trackingStartFrame"] = field["trackingStartFrame"]
    if "relink" in project.study.get("simpleAnalysis", {}):
        from guvstudio.selection.relink_settings import normalize

        plan["relinkSettings"] = normalize(project.study["simpleAnalysis"]["relink"])
    if field.get("smartLocator"):
        plan["smartLocator"] = field["smartLocator"]
    valid = [i for i, fr in enumerate(field["frames"]) if loc in fr["images"]]
    if not valid:
        raise ValueError("母项目未保存可核对的定位图")
    if valid != [i for i, status in enumerate(available) if status[loc] is None]:
        raise ValueError("定位图的可用帧与母项目不一致")
    if verify_index is not None and verify_index not in valid:
        raise ValueError("该帧缺少可核对的原始定位图。")
    from guvstudio.project.candidate_catalog import raw_digest, saved_digests

    fingerprints = saved_digests(project, field)
    bounds = None
    checked = (
        (valid if verify_index is None else [verify_index])
        if verify_indices is None
        else [i for i in verify_indices if i in valid]
    )
    for t in checked:
        if limit and t >= limit:
            break
        cancel()
        preview = project.root / "frames" / field["key"] / f"{t + 1:02}_c{loc}.webp"
        raw = data.plane(scene, source.z, times[t], loc)
        expected = fingerprints.get(times[t] + 1)
        if expected is not None:
            if expected != raw_digest(raw):
                raise ValueError(
                    f"{field['label']} 原始第 {times[t] + 1} 帧的定位像素与已保存项目不一致，请检查原图和 Z 层。"
                )
            continue
        if bounds is None:
            bounds = display.preview_bounds(plan)[loc]
        generated = display.displayed(display.resize_plane(raw)[0], bounds)
        ok, encoded = cv2.imencode(".webp", generated, [cv2.IMWRITE_WEBP_QUALITY, 76])
        saved = cv2.imdecode(np.fromfile(preview, dtype="uint8"), cv2.IMREAD_GRAYSCALE)
        if not ok or saved is None or not np.array_equal(saved, cv2.imdecode(encoded, cv2.IMREAD_GRAYSCALE)):
            raise ValueError(
                f"{field['label']} 原始第 {times[t] + 1} 帧与母项目定位图不匹配，请检查来源、Z 层和序列顺序"
            )
    if limit:
        plan["times"] = times[:limit]
        plan["availability"] = available[:limit]
    return plan
