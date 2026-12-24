"""Synthetic TIFF and OME header fixtures. Never depend on an experiment file."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.imaging import media
from guvstudio.imaging.tiff_acquisition import read


class TiffAcquisition(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.dir = Path(work.name)
        self.path = self.dir / "example.tif"

    def stack(self):
        stack = media.TiffStack(self.path)
        self.addCleanup(stack.reader.close)
        return stack

    def test_plane_coordinates_not_order_or_interval(self):
        # 2 times x 2 channels x 2 Z positions with deliberately different units.
        metadata = {
            "axes": "TCZYX",
            "Channel": {"Name": ["GFP", "Cy5"]},
            "TimeIncrement": 30.0,
            "PhysicalSizeX": 430.0,
            "PhysicalSizeY": 430.0,
            "PhysicalSizeXUnit": "nm",
            "PhysicalSizeYUnit": "nm",
            "Plane": {
                "ExposureTime": [40, 41, 120, 121, 0.05, 0.051, 130000, 131000],
                "ExposureTimeUnit": ["ms"] * 4 + ["s", "s", "µs", "µs"],
                "DeltaT": [0.0] * 4 + [30.0] * 4,
            },
        }
        tifffile.imwrite(self.path, np.zeros((2, 2, 2, 64, 64), np.uint16), ome=True, metadata=metadata)
        data = self.stack()
        with patch.object(tifffile.TiffPage, "asarray", side_effect=AssertionError("decoded pixels")):
            values = read(data, 0, 1, [1, 0], [1, 0])
        self.assertEqual(values[1, 1]["exposure_ms"], 131)
        self.assertEqual(values[1, 1]["delta_s"], 30)
        self.assertAlmostEqual(values[1, 1]["pixel_um_y"], 0.43)
        self.assertEqual(values[1, 0]["exposure_ms"], 51)
        self.assertEqual(values[0, 1]["exposure_ms"], 121)
        self.assertEqual(values[0, 0]["exposure_ms"], 41)
        self.assertEqual(values[0, 0]["bit_depth"], 16)

    def test_packed_scan_single_page_global_time_and_natural_sequence(self):
        for num in [10, 2]:
            xml = f"""<?xml version="1.0" encoding="UTF-8"?>
            <OME><Image ID="Image:0"><CreationDate>2025-01-01T00:00:{num:02d}.1234567Z</CreationDate>
            <Pixels ID="Pixels:0" Type="uint24" DimensionOrder="XYZCT"
                SizeT="1" SizeZ="1" SizeC="2" SizeX="64" SizeY="64"
                PhysicalSizeX="0.62" PhysicalSizeY="0.62" SignificantBits="24">
            <Channel ID="Channel:d0" SamplesPerPixel="1"/><TiffData/>
            <Plane TheC="0" TheT="{num}" TheZ="0" ExposureTime="{num / 20}" ExposureTimeUnit="s"/>
            </Pixels><DetectorSettings Gain="12" Binning="1x1"/>
            <LightSource Intensity="0.0625"/></Image></OME>"""
            tifffile.imwrite(
                self.dir / f"scan{num}.tif",
                np.zeros((64, 64, 3), np.uint8),
                photometric="rgb",
                metadata=None,
                description=xml,
            )
        series = media.ImageSeries(self.dir)
        with patch.object(tifffile.TiffPage, "asarray", side_effect=AssertionError("decoded pixels")):
            records = read(series, 0, 0, [0, 1], [0, 1, 2])
        self.assertEqual(len(records), 6)
        self.assertEqual(records[0, 0]["exposure_ms"], 100)
        row = records[1, 2]
        self.assertEqual(row, records[1, 0])
        self.assertIn("RGB 共用", row["exposure_source"])
        self.assertEqual(row["exposure_ms"], 500)
        self.assertEqual(row["gain"], 12)
        self.assertEqual(row["binning"], "1x1")
        self.assertEqual(row["bit_depth"], 8)
        self.assertEqual(row["light_intensity"], 0.0625)
        self.assertNotIn("laser_power", row)
        self.assertEqual(row["acquired_at_source"], "OME CreationDate")
        self.assertEqual(row["acquired_at"], "2025-01-01T00:00:10.1234567Z")
        self.assertEqual(row["pixel_um_x"], 0.62)
        self.assertEqual(series.pixel_um, 0.62)
        self.assertNotIn("delta_s", row)

    def test_standard_exif_seconds_no_scale_inferred_from_dpi(self):
        tifffile.imwrite(
            self.path,
            np.zeros((64, 64), np.uint16),
            resolution=(300, 300),
            resolutionunit="INCH",
            extratags=[(33434, "2I", 1, (1, 80), False)],
        )
        row = read(self.stack(), 0, 0, [0], [0])[0, 0]
        self.assertEqual(row["exposure_ms"], 12.5)
        self.assertIn("EXIF", row["exposure_source"])
        self.assertNotIn("pixel_um_x", row)

    def test_missing_exposure_never_inferred_from_time_increment(self):
        tifffile.imwrite(
            self.path,
            np.zeros((3, 64, 64), np.uint8),
            photometric="minisblack",
            ome=True,
            metadata={"axes": "TYX", "TimeIncrement": 9.0},
        )
        values = read(self.stack(), 0, 0, [0, 1, 2], [0])
        self.assertEqual(len(values), 3)
        for row in values.values():
            self.assertNotIn("exposure_ms", row)
            self.assertIn("曝光", row["note"])

    def test_ome_default_seconds_and_instrument_ids(self):
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <OME xmlns="http://www.openmicroscopy.org/Schemas/OME/2016-06">
        <Instrument ID="I"><Detector ID="D" Model="Model 123"/>
        <Objective ID="O1" NominalMagnification="10"/>
        <Objective ID="O2" Model="Plan" LensNA="1.3" NominalMagnification="63" Immersion="Oil"/>
        </Instrument>
        <Image ID="Image:0"><InstrumentRef ID="I"/><ObjectiveSettings ID="O2"/>
        <AcquisitionDate>2025-05-20T07:30:01Z</AcquisitionDate>
        <Pixels ID="Pixels:0" DimensionOrder="XYZCT" SizeT="1" SizeZ="1" SizeC="1"
          SizeX="64" SizeY="64" Type="uint8">
          <Channel ID="C0" ExcitationWavelength="488" EmissionWavelength="510" AcquisitionMode="WideField">
          <DetectorSettings ID="D" Gain="0" Binning="2x2" Voltage="100" VoltageUnit="mV"/></Channel>
          <TiffData/><Plane TheZ="0" TheT="0" TheC="0" ExposureTime="0.022"/>
        </Pixels></Image></OME>"""
        tifffile.imwrite(self.path, np.zeros((64, 64), np.uint8), description=xml, metadata=None)
        row = read(self.stack(), 0, 0, [0], [0])[0, 0]
        self.assertEqual(row["exposure_ms"], 22)
        self.assertEqual(row["magnification"], 63)
        self.assertEqual(row["objective"], "Plan")
        self.assertEqual(row["numerical_aperture"], 1.3)
        self.assertEqual(row["immersion"], "Oil")
        self.assertEqual(row["detector"], "Model 123")
        self.assertEqual(row["gain"], 0)
        self.assertEqual(row["voltage_v"], 0.1)
        self.assertEqual(row["acquisition_mode"], "WideField")
        self.assertEqual(row["excitation_nm"], 488)
        self.assertEqual(row["emission_nm"], 510)
        self.assertEqual(row["acquired_at_source"], "OME AcquisitionDate")

    def test_unrecognised_unit_never_guessed(self):
        tifffile.imwrite(
            self.path,
            np.zeros((64, 64), np.uint8),
            ome=True,
            metadata={"axes": "YX", "Plane": {"ExposureTime": [40.0], "ExposureTimeUnit": ["ticks"]}},
        )
        row = read(self.stack(), 0, 0, [0], [0])[0, 0]
        self.assertNotIn("exposure_ms", row)
        self.assertIn("单位", row["note"])
