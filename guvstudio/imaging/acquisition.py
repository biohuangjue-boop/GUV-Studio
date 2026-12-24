"""Optional acquisition records: one row per field, source frame, Z and measured channel."""

import csv
import math
import numbers
import struct

from guvstudio.imaging.czi import Dataset
from guvstudio.imaging.media import TIFF_EXTENSIONS, ImageSeries, TiffStack

CSV_FILE = "成像参数.csv"
INDEX = {
    "field": "视野编号",
    "scene": "原始视野序号",
    "frame": "原始帧",
    "z": "Z层",
    "channel": "通道编号",
    "channel_name": "通道名",
    "time_min": "时间(min)",
    "time_source": "分析时间来源",
    "applied_pixel_um": "分析采用标定(µm/px)",
    "size_unit": "尺寸单位",
}
# Explicit allow list. No original paths, user or sample descriptions, XML or image bytes.
COLUMNS = {
    "exposure_ms": "曝光时间(ms)",
    "exposure_source": "曝光记录来源",
    "source": "成像参数来源",
    "acquisition_mode": "采集模式",
    "dwell_us": "像素驻留时间(µs)",
    "scan_frame_s": "扫描帧耗时(s)",
    "averaging": "平均次数",
    "gain": "增益",
    "gain_unit": "增益单位",
    "digital_gain": "数字增益",
    "voltage_v": "检测器电压(V)",
    "offset": "偏移",
    "laser_line_nm": "激光线(nm)",
    "transmission_pct": "透射率(%)",
    "laser_power": "激光功率",
    "laser_power_unit": "激光功率单位",
    "light_intensity": "光源强度",
    "light_intensity_unit": "光源强度单位",
    "excitation_nm": "激发波长(nm)",
    "emission_nm": "发射波长(nm)",
    "detection_range_nm": "检测波段(nm)",
    "pinhole_airy": "针孔(AU)",
    "detector": "检测器",
    "objective": "物镜",
    "magnification": "物镜倍率(×)",
    "numerical_aperture": "数值孔径(NA)",
    "immersion": "浸液类型",
    "binning": "像素合并",
    "bit_depth": "位深(bit)",
    "pixel_um_x": "文件标定X(µm/px)",
    "pixel_um_y": "文件标定Y(µm/px)",
    "scale_source": "标定来源",
    "acquired_at": "文件记录时间",
    "acquired_at_source": "文件时间来源",
    "delta_s": "文件相对时间(s)",
    "delta_source": "相对时间来源",
    "note": "说明",
}
LABELS = {**INDEX, **COLUMNS}
_INTS = {"scene", "frame", "z", "channel", "bit_depth"}
_FLOATS = {
    "time_min",
    "applied_pixel_um",
    "exposure_ms",
    "dwell_us",
    "scan_frame_s",
    "averaging",
    "gain",
    "digital_gain",
    "voltage_v",
    "offset",
    "laser_line_nm",
    "transmission_pct",
    "laser_power",
    "light_intensity",
    "excitation_nm",
    "emission_nm",
    "pinhole_airy",
    "magnification",
    "numerical_aperture",
    "pixel_um_x",
    "pixel_um_y",
    "delta_s",
}


def _clean(values):
    result = {}
    for key, value in values.items():
        if key not in COLUMNS or value is None:
            continue
        if isinstance(value, numbers.Real):
            if math.isfinite(value):
                result[key] = int(value) if isinstance(value, numbers.Integral) else float(value)
        elif isinstance(value, str) and value.strip():
            result[key] = " ".join(value.split())[:480]
    return result


def read(dataset, scene, z, times, channels):
    """Return optional metadata only. Coordinates here are the reader's zero-based indices."""
    if isinstance(dataset, Dataset):
        from guvstudio.imaging import czi_acquisition as reader
    elif isinstance(dataset, TiffStack) or (
        isinstance(dataset, ImageSeries) and any(p.suffix.lower() in TIFF_EXTENSIONS for p in dataset.files)
    ):
        from guvstudio.imaging import tiff_acquisition as reader
    else:
        return {}
    times, channels = tuple(times), tuple(channels)
    try:
        records = reader.read(dataset, scene, z, times, channels)
    except (OSError, ValueError, LookupError, TypeError, ArithmeticError, SyntaxError, struct.error) as exc:
        # An optional vendor metadata block must not invalidate measurements.
        return {
            (t, c): {"note": f"无法解析可选成像参数（{type(exc).__name__}），未推断曝光。"}
            for t in times
            for c in channels
        }
    return {
        (t, c): _clean(records.get((t, c)) or {"note": "本帧此通道没有可用成像参数。"})
        for t in times
        for c in channels
    }


def attach(field, dataset, plan):
    """Keep metadata independent of the number of tracked or admitted objects."""
    z, scene = plan["source"].z, plan["scene"]
    times = [frame["sourceFrame"] - 1 for frame in field["frames"]]
    channels = [ch["id"] for ch in field.get("imageChannels", field["channels"])]
    records = read(dataset, scene, z, times, channels)
    if records:
        field["acquisition"] = {"version": 1, "scene": scene + 1, "z": z + 1}
        for t, frame in zip(times, field["frames"], strict=True):
            frame["acquisition"] = {str(c): records[t, c] for c in channels}


def _csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_csv(stage, fields, check=lambda: None):
    if not any(f.get("acquisition") for f in fields):
        return
    with (stage / "results" / CSV_FILE).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(LABELS.values())
        for field in fields:
            info = field.get("acquisition")
            if not info:
                continue
            for frame in field["frames"]:
                check()
                for ch in field.get("imageChannels", field["channels"]):
                    values = frame.get("acquisition", {}).get(str(ch["id"]), {})
                    keys = {
                        "field": field["key"],
                        "scene": info["scene"],
                        "frame": frame["sourceFrame"],
                        "z": info["z"],
                        "channel": ch["id"] + 1,
                        "channel_name": ch["name"],
                        "time_min": frame.get("minute"),
                        "time_source": field.get("timeSource"),
                        "applied_pixel_um": field.get("pixelUm"),
                        "size_unit": field["spatialUnit"],
                    }
                    writer.writerow([_csv_cell(keys.get(k) if k in INDEX else values.get(k)) for k in LABELS])


def iter_csv(stream):
    """Read only the known columns from an approved report stream. Never interpret expressions."""
    reader = csv.DictReader(stream)
    if not set(INDEX.values()).issubset(reader.fieldnames or ()):
        raise ValueError("成像参数表缺少视野、时间或通道信息。")
    for row in reader:
        out = {}
        for k, header in LABELS.items():
            value = row.get(header)
            if value in (None, ""):
                out[k] = None
            elif k in _INTS:
                out[k] = int(value)
            elif k in _FLOATS:
                try:
                    number = float(value)
                except ValueError:
                    out[k] = value
                else:
                    out[k] = number if math.isfinite(number) else None
            else:
                out[k] = value
        yield out
