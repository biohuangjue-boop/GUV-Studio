"""Report microscope settings without decoding pixels or changing analysis calibration."""

import math
import re
import xml.etree.ElementTree as ET
from datetime import datetime

import tifffile

from guvstudio.imaging.media import (
    MICROMETERS,
    SECONDS,
    TIFF_EXTENSIONS,
    imagej_size,
    xml_children,
)

# OME 2016-06 defaults are seconds, micrometres and nanometres respectively.
# An explicit but unrecognised unit is never interpreted as the default.
_SECONDS = {**SECONDS, "us": 1e-6, "ns": 1e-9}
_INVALID = (ValueError, TypeError, KeyError, IndexError, OverflowError, OSError, ET.ParseError)


def _number(raw, factor=1):
    try:
        if isinstance(raw, (list, tuple)):
            numerator, denominator = raw
            raw = numerator / denominator
        n = float(raw) * factor
        return n if math.isfinite(n) and n >= 0 else None
    except (ValueError, TypeError, OverflowError, ZeroDivisionError):
        return None


def _label(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"[\w(][\w .+×()%-]{0,99}", value):
        return value
    return None


def _date(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"\d{4}:\d\d:\d\d \d\d:\d\d:\d\d", value):
        value = value.replace(":", "-", 2).replace(" ", "T")
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return None
    return value if re.fullmatch(r"[0-9TZ .:+-]{10,40}", value) else None


def _child(node, key):
    return next(iter(xml_children(node, key)), None) if node is not None else None


def _attributes(node, key):
    found = _child(node, key)
    return found.attrib if found is not None else {}


def _image_settings(reader, scene, page):
    """Index only the chosen OME Image. Never follow a referenced file."""
    common = {"source": "TIFF"}
    if not reader.ome_metadata:
        ij = reader.imagej_metadata or {}
        if ij:
            common["source"] = "ImageJ TIFF"
            scale = imagej_size(page, ij)
            if scale:
                common.update(pixel_um_x=scale, pixel_um_y=scale, scale_source="ImageJ TIFF")
        return common, [], {}, {}
    root = ET.fromstring(reader.ome_metadata)
    images = xml_children(root, "Image")
    image = images[scene]
    pixels = _child(image, "Pixels")
    if pixels is None:
        raise ValueError("Missing OME Pixels")
    common["source"] = "OME-TIFF"
    for axis in ("X", "Y"):
        attr = "PhysicalSize" + axis
        scale = _number(pixels.get(attr), MICROMETERS.get(pixels.get(attr + "Unit", "µm")))
        if scale:
            common["pixel_um_" + axis.lower()] = scale
            common["scale_source"] = "OME PhysicalSize"
    for tag in ("AcquisitionDate", "CreationDate"):
        node = _child(image, tag)
        if node is not None and (time := _date(node.text)):
            common.update(acquired_at=time, acquired_at_source="OME " + tag)
            break

    # Resolve settings only via their OME IDs, not the first instrument in the file.
    objective_id = _attributes(image, "ObjectiveSettings").get("ID")
    instrument_id = _attributes(image, "InstrumentRef").get("ID")
    detectors = {}
    for instrument in xml_children(root, "Instrument"):
        if instrument_id and instrument.get("ID") != instrument_id:
            continue
        for objective in xml_children(instrument, "Objective"):
            if objective_id and objective.get("ID") == objective_id:
                common.update(
                    objective=_label(objective.get("Model")),
                    magnification=_number(objective.get("NominalMagnification")),
                    numerical_aperture=_number(objective.get("LensNA")),
                    immersion=_label(objective.get("Immersion")),
                )
        for detector in xml_children(instrument, "Detector"):
            if detector.get("ID"):
                detectors[detector.get("ID")] = _label(detector.get("Model"))

    # Some exported RGB scans put a single detector and light setting under Image.
    # Retain intensity as an unscaled instrument value, not a laser power or percentage.
    settings = xml_children(image, "DetectorSettings")
    if len(settings) == 1:
        common.update(
            gain=_number(settings[0].get("Gain")),
            gain_unit=_label(settings[0].get("GainUnit")),
            binning=_label(settings[0].get("Binning")),
        )
    sources = xml_children(image, "LightSource")
    if len(sources) == 1 and (intensity := _number(sources[0].get("Intensity"))) is not None:
        common.update(
            light_intensity=intensity,
            light_intensity_unit=_label(sources[0].get("IntensityUnit")) or "单位未注明",
        )
    planes = {}
    recorded_planes = xml_children(pixels, "Plane")
    for plane in recorded_planes:
        try:
            key = tuple(int(plane.attrib["The" + axis]) for axis in "ZTC")
        except (ValueError, KeyError):
            continue
        # Duplicated coordinates cannot identify a unique exposure.
        planes[key] = plane.attrib if key not in planes else None
    channels = xml_children(pixels, "Channel")
    if (
        len(images) == len(reader.pages) == len(recorded_planes) == len(planes) == 1
        and pixels.get("SizeT") == pixels.get("SizeZ") == "1"
        and len(channels) <= 1
    ):
        # Each scan file stores one page but retains its global TheT. The frame
        # in that file has local index zero even when only a subset was loaded.
        (z, _, c), plane = next(iter(planes.items()))
        planes = {(z, 0, c): plane}
    return common, channels, planes, detectors


def _channel(record, channel, detectors):
    record["acquisition_mode"] = _label(channel.get("AcquisitionMode"))
    for key, name in (("excitation_nm", "ExcitationWavelength"), ("emission_nm", "EmissionWavelength")):
        factor = MICROMETERS.get(channel.get(name + "Unit", "nm"))
        if factor:
            record[key] = _number(channel.get(name), factor * 1000)
    settings = _attributes(channel, "DetectorSettings")
    record["detector"] = detectors.get(settings.get("ID"))
    if "Gain" in settings:
        record["gain"] = _number(settings["Gain"])
        record["gain_unit"] = _label(settings.get("GainUnit"))
    if "Binning" in settings:
        record["binning"] = _label(settings["Binning"])
    if "Voltage" in settings:
        factor = {"V": 1, "mV": 0.001, "kV": 1000}.get(settings.get("VoltageUnit", "V"))
        record["voltage_v"] = _number(settings["Voltage"], factor)


def _page_fields(page):
    # EXIF 33434 ExposureTime is a rational in seconds. EXIF DateTimeOriginal
    # is distinct from TIFF DateTime, which may be a conversion time.
    tags = page.tags
    exif = tags.valueof(34665, {}) or {}
    if not isinstance(exif, dict):
        exif = {}
    exposure = _number(tags.valueof(33434, exif.get("ExposureTime")), 1000)
    date = _date(tags.valueof(36867, exif.get("DateTimeOriginal")))
    fields = {"bit_depth": int(page.bitspersample)}
    if exposure is not None:
        fields.update(exposure_ms=exposure, exposure_source="TIFF/EXIF ExposureTime（s）")
    if date:
        fields.update(acquired_at=date, acquired_at_source="EXIF DateTimeOriginal")
    return fields


def _record(index, page_fields, z, t, channel, rgb):
    common, channels, planes, detectors = index
    row = {**page_fields, **common}
    if channel < len(channels):
        _channel(row, channels[channel], detectors)
    if row.get("gain") is not None and not row.get("gain_unit"):
        row["gain_unit"] = "单位未注明"
    plane = planes.get((z, t, channel), {})
    notes = []
    if plane is None:
        notes.append("OME 同一坐标存在多条平面记录。")
    else:
        if "ExposureTime" in plane:
            unit = plane.get("ExposureTimeUnit", "s")
            factor = _SECONDS.get(unit)
            ms = _number(plane["ExposureTime"], factor * 1000) if factor else None
            if ms is not None:
                row.update(exposure_ms=ms, exposure_source=f"OME Plane ExposureTime（{unit}）")
            else:
                notes.append("OME 曝光值或单位无法识别。")
        row["delta_s"] = _number(plane.get("DeltaT"), _SECONDS.get(plane.get("DeltaTUnit", "s")))
    if row.get("delta_s") is not None:
        row["delta_source"] = "OME Plane DeltaT"
    if "exposure_ms" not in row:
        notes.append("未找到该平面可用的曝光时间。")
    if rgb:
        notes.append("合并 RGB 图像的分量共用平面记录，未提供独立分色曝光。")
        if "exposure_source" in row:
            row["exposure_source"] += " · RGB 共用"
    if notes:
        row["note"] = "".join(notes)
    return {k: v for k, v in row.items() if v is not None}


def read(dataset, scene, z, times, channels):
    """Return per-frame, per-channel metadata using the same indices as the decoder."""
    result = {}
    channels = tuple(channels)
    files = getattr(dataset, "files", ())
    if files:
        for t in times:
            if scene or z or t < 0 or t >= len(files) or files[t].suffix.lower() not in TIFF_EXTENSIONS:
                continue
            try:
                with tifffile.TiffFile(files[t]) as reader:
                    page = reader.pages[0]
                    index = _image_settings(reader, 0, page)
                    fields = _page_fields(page)
                    rgb = page.samplesperpixel > 1
                    for c in channels:
                        if c in dataset.channels:
                            result[t, c] = _record(index, fields, 0, 0, 0, rgb)
            except _INVALID:
                for c in channels:
                    result[t, c] = {"source": "TIFF", "note": "此帧无法读取成像参数。"}
        return result

    reader = dataset.reader
    series = reader.series[scene]
    index = _image_settings(reader, scene, series.keyframe)
    for t in times:
        pages = {}
        for c in channels:
            loc = dataset.locations.get((scene, z, t, c))
            if loc is None:
                continue
            page_num = loc[0]
            try:
                if page_num not in pages:
                    page = series.pages[page_num]
                    # Frames in compressed TIFF stacks may have distinct EXIF fields.
                    if not hasattr(page, "tags"):
                        page = page.aspage()
                    pages[page_num] = _page_fields(page), page.samplesperpixel > 1
                fields, rgb = pages[page_num]
                result[t, c] = _record(index, fields, z, t, c // 3 if rgb else c, rgb)
            except _INVALID:
                result[t, c] = {"source": "TIFF", "note": "此平面无法读取成像参数。"}
    return result
