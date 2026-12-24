"""Read white-listed acquisition fields, never the full XML or pixel payload.

The main channel definitions apply to the acquisition. The subblock at an exact
(S, Z, T, C) can additionally record actual exposure and acquisition time.
"""

import math
import re
import struct
import xml.etree.ElementTree as ET
from datetime import datetime

from guvstudio.imaging.czi import CziError, unpack, xml_metadata

_SECONDS = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "μs": 1e-6, "ms": 1e-3, "s": 1.0}
_ERRORS = (CziError, ET.ParseError, LookupError, OSError, ValueError, OverflowError, struct.error)


def _number(value):
    try:
        n = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return n if math.isfinite(n) else None


def _label(value):
    if not value:
        return None
    value = " ".join(value.split())
    if not value or value[0] in "=+-@" or len(value) > 120:
        return None
    return value


def _unit(node, default=None):
    return (node.get("Unit") or node.get("unit") or node.get("Units") or default or "").strip()


def _time(node, multiple, default="s"):
    if node is None:
        return None
    factor = _SECONDS.get(_unit(node, default))
    value = _number(node.text)
    if value is None or value < 0 or factor is None:
        return None
    return _number(value * (factor * multiple))


def _exposure(values, parent, kind):
    # Some ZEN XML branches have different conventions for unqualified ExposureTime.
    # Never use a guessed multiplier, the shading reference or another channel's time.
    node = parent.find("ExposureTime") if parent is not None else None
    if node is None:
        return
    unit = _unit(node, node.get("ExposureTimeUnit") or parent.findtext("ExposureTimeUnit"))
    ms = _time(node, 1000, unit)
    if ms is None:
        values.pop("exposure_ms", None)
        values.pop("exposure_source", None)
        original = _number(node.text)
        recorded = "" if original is None else f"（原值 {original:g}）"
        values["note"] = f"{kind}的曝光时间数值或单位不明确{recorded}，未换算。"
    else:
        values.pop("note", None)
        values.update(exposure_ms=ms, exposure_source=f"CZI {kind} ExposureTime ({unit})")


def _information(xml):
    common = {"source": "ZEISS CZI"}
    for axis in "XY":
        value = _number(xml.findtext(f".//Scaling/Items/Distance[@Id='{axis}']/Value"))
        if value and value > 0 and math.isfinite(value * 1e6):
            common["pixel_um_" + axis.lower()] = value * 1e6
            common["scale_source"] = "CZI Scaling/Distance (m)"
    image = xml.find(".//Information/Image")
    if image is None:
        return common, {}
    ref = image.find("ObjectiveSettings/ObjectiveRef")
    identifier = ref.get("Id") if ref is not None else None
    objectives = xml.findall(".//Information/Instrument/Objectives/Objective")
    chosen = [o for o in objectives if o.get("Id") == identifier] if identifier else objectives
    if len(chosen) == 1:
        obj = chosen[0]
        common.update(
            objective=_label(obj.get("Name") or obj.findtext("Manufacturer/Model")),
            magnification=_number(obj.findtext("NominalMagnification")),
            numerical_aperture=_number(obj.findtext("LensNA")),
            immersion=_label(obj.findtext("Immersion")),
        )
    channels = {}
    ambiguous = set()
    for index, node in enumerate(image.findall("Dimensions/Channels/Channel")):
        # Dataset labels channels by XML order. Do not pair optics with a different label.
        match = re.fullmatch(r"Channel:(\d+)", node.get("Id", ""))
        channel = int(match[1]) if match else index
        if channel != index:
            ambiguous.update((index, channel))
        channels[index] = _channel(node)
    for index in ambiguous:
        channels[index] = {
            "note": "通道编号与文件中的排列顺序不一致。仅显示可定位到当前平面的记录及公共参数。"
        }
    return common, channels


def _channel(node):
    values = dict(
        acquisition_mode=_label(node.findtext("AcquisitionMode")),
        excitation_nm=_number(node.findtext("ExcitationWavelength")),
        emission_nm=_number(node.findtext("EmissionWavelength")),
        detection_range_nm=_label(node.findtext("DetectionWavelength/Ranges")),
        pinhole_airy=_number(node.findtext("PinholeSizeAiry")),
        digital_gain=_number(node.findtext("DetectorSettings/DigitalGain")),
        voltage_v=_number(node.findtext("DetectorSettings/Voltage")),
        offset=_number(node.findtext("DetectorSettings/Offset")),
        binning=_label(node.findtext("DetectorSettings/Binning")),
        dwell_us=_time(node.find("LaserScanInfo/PixelTime"), 1e6),
        scan_frame_s=_time(node.find("LaserScanInfo/FrameTime"), 1),
        averaging=_number(node.findtext("LaserScanInfo/Averaging")),
    )
    detector = node.find("DetectorSettings/Detector")
    if detector is not None:
        label = detector.get("Name") or detector.get("Id") or detector.text
        values["detector"] = _label((label or "").removeprefix("Detector:"))
    gain = node.find("DetectorSettings/Gain")
    if gain is not None:
        values.update(gain=_number(gain.text), gain_unit=_label(_unit(gain)))
    # This is the configured illumination, not the dye's peak or rated instrument output.
    lines = node.findall("LightSourcesSettings/LightSourceSettings")
    if len(lines) == 1:
        light = lines[0]
        values["laser_line_nm"] = _number(light.findtext("Wavelength"))
        fraction = _number(light.findtext("Transmission"))
        if fraction is not None and 0 <= fraction <= 1:
            values["transmission_pct"] = round(fraction * 100, 10)
        power = light.find("Power")
        if power is not None and _unit(power) in {"mW", "µW", "uW", "W", "%"}:
            values.update(laser_power=_number(power.text), laser_power_unit=_unit(power))
    _exposure(values, node, "通道")
    _exposure(values, node.find("DetectorSettings"), "通道探测器")
    return values


def _subblock(stream, plane, values):
    stream.seek(plane.offset)
    if not stream.read(16).startswith(b"ZISRAWSUBBLOCK"):
        raise CziError("子块头无效")
    stream.seek(plane.offset + 32)
    size = unpack(stream, "<i")[0]
    if not size:
        return
    if not 0 < size <= 4 * 1024**2:
        raise CziError("子块元数据长度异常")
    stream.seek(plane.offset + 32 + max(256, 48 + 20 * plane.dimensions))
    tags = ET.fromstring(stream.read(size).rstrip(b"\x00")).find("Tags")
    if tags is None:
        return
    stamp = _label(tags.findtext("AcquisitionTime"))
    if stamp:
        try:
            datetime.fromisoformat(stamp)
        except ValueError:
            pass
        else:
            values["acquired_at"] = stamp
            values["acquired_at_source"] = "CZI 当前平面 Tags/AcquisitionTime"
    _exposure(values, tags, "当前平面")
    # DetectorState is either an XML subtree or an XML string escaped by ZEN.
    state = tags.find("DetectorState")
    if state is not None:
        if (state.text or "").lstrip().startswith("<"):
            state = ET.fromstring(state.text.strip())
        nodes = [parent for parent in state.iter() for _ in parent.findall("ExposureTime")]
        if len(nodes) == 1:
            _exposure(values, nodes[0], "当前平面探测器")


def read(dataset, scene, z, times, channels):
    """Return per-plane fields indexed by the reader's zero-based (T, C)."""
    result = {}
    with dataset.path.open("rb") as stream:
        # Each thread owns its Dataset. Cache only the plain, allow-listed values.
        if not hasattr(dataset, "_czi_acquisition"):
            stream.seek(80)
            pos = unpack(stream, "<iqqiq")[2]
            xml = xml_metadata(stream, pos)
            common, settings = _information(xml)
            # TimeStamps may be per T, or per plane. Only expose an unambiguous T index.
            count = _number(xml.findtext(".//Information/Image/SizeT"))
            timestamps = getattr(dataset, "seconds", ())
            per_t = count is not None and count == len(timestamps)
            dataset._czi_acquisition = common, settings, per_t
        common, settings, per_t = dataset._czi_acquisition
        channels = tuple(channels)
        for t in times:
            for c in channels:
                key = scene, z, t, c
                plane = dataset.entries.get(key)
                values = {**common, **settings.get(c, {})}
                if plane is None or key in dataset.duplicates:
                    values.pop("exposure_ms", None)
                    values.pop("exposure_source", None)
                    values["note"] = "当前平面缺失或不唯一。"
                else:
                    if per_t and 0 <= t < len(dataset.seconds):
                        values["delta_s"] = _number(dataset.seconds[t])
                        values["delta_source"] = (
                            "CZI TimeStamps（同一轮各视野和通道共用，单通道时刻见文件记录时间）"
                        )
                    values["bit_depth"] = {0: 8, 1: 16}.get(plane.pixel_type)
                    try:
                        _subblock(stream, plane, values)
                    except _ERRORS:
                        values["note"] = "当前平面的元数据无法读取，仅显示文件与通道设置。"
                if "exposure_ms" not in values and "note" not in values:
                    values["note"] = (
                        "激光扫描未记录相机曝光时间。像素驻留与帧扫描时间分别列出。"
                        if "LaserScanning" in (values.get("acquisition_mode") or "")
                        else "文件未提供可用的通道或平面曝光时间。"
                    )
                result[t, c] = {name: value for name, value in values.items() if value is not None}
    return result
