"""Trace the reference and actual per-observation sampling geometry without changing legacy row offsets."""

import csv

from guvstudio.measurement.region_signal import WIDTH_HEADERS, saved_widths

FILE = "膜区分界明细.csv"


def method(fields):
    first = fields[0].get("regionFluorescence")
    if not any((f.get("regionFluorescence") or {}).get("calibration") for f in fields):
        return first
    return dict(
        version=4,
        description=(
            "各视野独立校准。先检查分析首帧的同名参考通道，优先多球共识，其次参考单球，"
            "无可靠峰时使用备用宽度。各视野的依据见统计设置，各球每帧的实际间隔见荧光明细。"
            "膜区与内部剔除相邻轮廓和膜带重叠，至少 9 个有效像素且保留不少于一半。"
            "全轮廓内取边界上及以内的全部像素，不含外侧膜带。"
            + (
                "小球自适应只缩短内部间隔，读数可能混入膜信号。"
                if any((f.get("regionFluorescence") or {}).get("adaptive") for f in fields)
                else ""
            )
        ),
        fields={f["key"]: f.get("regionFluorescence") for f in fields},
    )


def write(stage, study, check):
    options = study.get("simpleAnalysis") or {}
    path = stage / "results" / FILE
    if not options.get("regionPolicy"):
        # Called in a private staged copy. Do not carry over an obsolete audit.
        path.unlink(missing_ok=True)
        return
    with path.open("w", encoding="utf-8-sig", newline="") as dest:
        writer = csv.writer(dest)
        writer.writerow(
            [
                "视野编号",
                "视野",
                "原始帧",
                "GUV编号",
                "参考通道",
                "参考帧",
                "分界依据",
                "代表编号",
                "通过数",
                "检查数",
                "基础间隔(px)",
                *WIDTH_HEADERS,
                "间隔已缩短",
                "内部起点距轮廓大于(px)",
                "膜区几何像素数",
                "内部几何像素数",
                "说明",
            ]
        )
        for field in study["fields"]:
            info = field["regionFluorescence"]
            ref = info.get("calibration") or options.get("regionCalibration") or {}
            label = {
                "frame": "多球共识",
                "reference": "单球参考",
                "fixed": "备用宽度",
                "single": "指定球",
            }.get(ref.get("scope"), "统一宽度")
            for frame in field["frames"]:
                check()
                for row in frame["objects"]:
                    widths = saved_widths(field, frame, row[0])
                    vals = max(row[25].values(), key=lambda v: v[2] + v[7], default=None)
                    writer.writerow(
                        [
                            field["key"],
                            field["label"],
                            frame["sourceFrame"],
                            row[0],
                            ref.get("channelName"),
                            ref.get("frame"),
                            label,
                            ref.get("representative"),
                            ref.get("accepted"),
                            ref.get("examined"),
                            info["gapPx"],
                            *widths,
                            "是" if widths[2] < info["gapPx"] else "否",
                            widths[0] + widths[2],
                            vals[2] if vals else None,
                            vals[7] if vals else None,
                            ref.get("reason"),
                        ]
                    )
