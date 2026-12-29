"""Read just the applicable confirmed CSV rows for a GUV. No JavaScript execution."""

import csv
from math import isfinite

from guvstudio.agent.access import checked, require


def _read(folder, filename, field, track):
    path = checked(folder, "正式统计/" + filename, optional=True)
    if path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row.get("视野编号") == field and row.get("GUV编号") == track:
                    yield row


def _metric(row, key, count=None):
    n = int(row[count or key + "有效帧数"])
    value = row[key + "均值"]
    sd = row[key + "样本标准差"]
    require(n >= 0 and bool(value) == (n > 0) and bool(sd) == (n >= 2), "单球统计缺少必要数据。")
    mean, sd = float(value) if value else None, float(sd) if sd else None
    require((mean is None or isfinite(mean)) and (sd is None or isfinite(sd) and sd >= 0), "单球统计值无效。")
    return {"n": n, "mean": mean, "sd": sd}


def read(folder, field, track):
    """Legacy results and IDs with no selected resolved frames have no formal summary."""
    from guvstudio.reporting.track_summary import CHANNELS, CORE, SIZE_KEYS, ZONES

    saved = next(_read(folder, "按编号轨迹.csv", field, track), None)
    if not saved or "实测等效直径均值" not in saved:
        return None
    unit = saved["尺寸单位"]
    sizes = [_metric(saved, key, "入选尺寸实测帧数") for key in SIZE_KEYS]
    data = dict(
        scope="selected_resolved_frames", sd_method="sample_n_minus_1",
        frames=int(saved["入选身份明确帧数"]), first_frame=int(saved["首次入选原始帧"]),
        last_frame=int(saved["末次入选原始帧"]),
        diameter=dict(unit=unit, **sizes[0]), area=dict(unit=unit + "²", **sizes[1]),
        channels=[], shape={},
    )
    names = ("core", "core_net", "whole", "whole_net", "membrane", "membrane_net",
             "interior", "interior_net", "membrane_minus_interior")
    for row in _read(folder, CHANNELS, field, track):
        require(len(data["channels"]) < 256, "单球统计通道超出支持范围。")
        metrics = {
            name: _metric(row, key) for name, key in zip(names, CORE + ZONES, strict=True)
            if key + "均值" in row
        }
        data["channels"].append(dict(
            channel=int(row["通道编号"]), name=row["通道名"], unit=row["强度单位"],
            kind="brightfield" if row["信号类型"] == "明场灰度" else "fluorescence",
            **metrics,
        ))
    shape = next(_read(folder, "入选按编号形状.csv", field, track), None)
    if shape:
        from guvstudio.measurement.morphology import KEYS, NAMES

        for i, (slug, name) in enumerate(zip(("outline_area", *KEYS), ("实测轮廓面积", *NAMES), strict=True)):
            metric = _metric(shape, name, name + "有效数")
            data["shape"][slug] = dict(unit=unit + "²" if i == 0 else unit if i <= 3 else None, **metric)
    return data
