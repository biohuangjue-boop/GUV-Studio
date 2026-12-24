"""Synthetic metadata-only CZI fixtures. No microscopy files are needed."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from guvstudio.imaging import acquisition, czi_acquisition
from guvstudio.imaging.czi import Dataset, Plane


def fixture(path, channels, planes):
    # Only write the XML and the subblock headers. No pixels should be requested.
    xml = f"""<ImageDocument><Metadata>
        <Scaling><Items>
            <Distance Id="X"><Value>2e-7</Value></Distance>
            <Distance Id="Y"><Value>2e-7</Value></Distance>
        </Items></Scaling>
        <Information>
        <Document><UserName>private-metadata</UserName></Document>
        <Instrument>
          <Objectives>
            <Objective Id="Objective:0" Name="Inactive" />
            <Objective Id="Objective:1" Name="Plan 20x">
              <NominalMagnification>20</NominalMagnification>
              <LensNA>0.8</LensNA><Immersion>Air</Immersion>
            </Objective>
          </Objectives>
          <LightSources><LightSource><Power Unit="mW">500</Power></LightSource></LightSources>
        </Instrument>
        <Image>
            <SizeT>2</SizeT>
            <ObjectiveSettings><ObjectiveRef Id="Objective:1" /></ObjectiveSettings>
            <Dimensions><Channels>{channels}</Channels></Dimensions>
        </Image>
        </Information></Metadata></ImageDocument>""".encode()
    dataset = Dataset.__new__(Dataset)
    dataset.path = path
    dataset.entries = {}
    dataset.duplicates = set()
    dataset.seconds = [0, 2.5]
    with path.open("wb") as stream:
        stream.seek(80)
        stream.write(struct.pack("<iqqiq", 0, 128, 256, 0, 0))
        stream.seek(256 + 32)
        stream.write(struct.pack("<i", len(xml)))
        stream.seek(256 + 288)
        stream.write(xml)
        for i, (key, tags) in enumerate(planes.items()):
            offset = 8192 + i * 1024
            dataset.entries[key] = Plane(offset, 4, 64, 64, 1, 0)
            block = f"<METADATA><Tags>{tags}</Tags></METADATA>".encode()
            stream.seek(offset)
            stream.write(b"ZISRAWSUBBLOCK")
            stream.seek(offset + 32)
            stream.write(struct.pack("<i", len(block)))
            stream.seek(offset + 288)
            stream.write(block)
    return dataset


class CziAcquisitionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "acquisition.czi"

    def test_channel_settings_and_plane_overrides_are_independent(self):
        data = fixture(
            self.path,
            """
            <Channel Id="Channel:0"><ExposureTime Unit="s">0.04</ExposureTime></Channel>
            <Channel Id="Channel:1"><DetectorSettings>
              <ExposureTime>70</ExposureTime><ExposureTimeUnit>ms</ExposureTimeUnit>
              <Gain Unit="dB">5.1</Gain><Binning>2x2</Binning>
            </DetectorSettings></Channel>""",
            {
                (0, 0, 0, 0): '<ExposureTime Unit="µs">500</ExposureTime>',
                (0, 0, 0, 1): "",
                (0, 0, 1, 0): "",
                (0, 0, 1, 1): """
                    <DetectorState>&lt;Detector&gt;&lt;ExposureTime Unit="ns"&gt;3000000&lt;/ExposureTime&gt;&lt;/Detector&gt;</DetectorState>
                    <AcquisitionTime>2025-01-02T03:04:05Z</AcquisitionTime>""",
                (1, 2, 1, 1): '<ExposureTime Unit="ms">0</ExposureTime>',
            },
        )
        with patch.object(czi_acquisition, "xml_metadata", wraps=czi_acquisition.xml_metadata) as xml:
            rows = acquisition.read(data, 0, 0, [0, 1], [0, 1])
            other = acquisition.read(data, 1, 2, [1], [1])
            self.assertEqual(xml.call_count, 1)
        for key, ms in {(0, 0): 0.5, (0, 1): 70, (1, 0): 40, (1, 1): 3}.items():
            self.assertAlmostEqual(rows[key]["exposure_ms"], ms)
        self.assertEqual(other[1, 1]["exposure_ms"], 0)
        self.assertIn("通道", rows[1, 0]["exposure_source"])
        self.assertIn("当前平面", rows[1, 1]["exposure_source"])
        self.assertIn("(ns)", rows[1, 1]["exposure_source"])
        self.assertEqual(rows[1, 1]["delta_s"], 2.5)
        self.assertEqual(rows[1, 1]["acquired_at"], "2025-01-02T03:04:05Z")
        self.assertIn("Tags/AcquisitionTime", rows[1, 1]["acquired_at_source"])
        self.assertNotIn("acquired_at", rows[0, 1])
        self.assertNotIn("gain", rows[0, 0])
        self.assertEqual(rows[0, 1]["gain"], 5.1)
        self.assertEqual(rows[0, 1]["gain_unit"], "dB")
        self.assertEqual(rows[0, 1]["binning"], "2x2")
        self.assertNotIn("private-metadata", json.dumps(list(rows.values()), allow_nan=False))

    def test_confocal_scan_times_do_not_fill_camera_exposure(self):
        data = fixture(
            self.path,
            """<Channel Id="Channel:0">
              <AcquisitionMode>LaserScanningConfocalMicroscopy</AcquisitionMode>
              <ExcitationWavelength>644</ExcitationWavelength><EmissionWavelength>670</EmissionWavelength>
              <DetectionWavelength><Ranges>620-700</Ranges></DetectionWavelength>
              <PinholeSizeAiry>1</PinholeSizeAiry>
              <DetectorSettings><Detector Id="Detector:Airyscan"/><DigitalGain>1</DigitalGain>
                <Voltage>700</Voltage><Offset>0</Offset></DetectorSettings>
              <LaserScanInfo><PixelTime>1e-6</PixelTime><FrameTime>9.65</FrameTime>
                <Averaging>2</Averaging></LaserScanInfo>
              <LightSourcesSettings><LightSourceSettings><Wavelength>640</Wavelength>
                <Transmission>0.0025</Transmission></LightSourceSettings></LightSourcesSettings>
            </Channel>""",
            {(0, 0, 0, 0): ""},
        )
        data.seconds = [0, 1, 2, 3]
        row = acquisition.read(data, 0, 0, [0], [0])[0, 0]
        self.assertNotIn("delta_s", row)
        self.assertNotIn("exposure_ms", row)
        self.assertIn("激光扫描", row["note"])
        self.assertNotIn("laser_power", row)
        self.assertAlmostEqual(row["pixel_um_x"], 0.2)
        self.assertAlmostEqual(row["pixel_um_y"], 0.2)
        expected = dict(
            objective="Plan 20x",
            immersion="Air",
            numerical_aperture=0.8,
            magnification=20,
            bit_depth=16,
            detector="Airyscan",
            digital_gain=1,
            voltage_v=700,
            offset=0,
            excitation_nm=644,
            emission_nm=670,
            laser_line_nm=640,
            transmission_pct=0.25,
            pinhole_airy=1,
            averaging=2,
            detection_range_nm="620-700",
            dwell_us=1,
            scan_frame_s=9.65,
        )
        for key, value in expected.items():
            self.assertEqual(row[key], value, key)

    def test_missing_or_ambiguous_exposure_never_falls_back_to_another_plane(self):
        data = fixture(
            self.path,
            '<Channel Id="Channel:0"><ExposureTime Unit="ms">15</ExposureTime></Channel>',
            {(0, 0, 0, 0): "<ExposureTime>3000</ExposureTime>", (0, 0, 1, 0): ""},
        )
        data.duplicates.add((0, 0, 1, 0))
        rows = acquisition.read(data, 0, 0, [0, 1, 2], [0])
        self.assertIn("单位", rows[0, 0]["note"])
        self.assertIn("3000", rows[0, 0]["note"])
        for row in rows.values():
            self.assertNotIn("exposure_ms", row)
            self.assertNotIn("exposure_source", row)
            self.assertIn("note", row)

    def test_conflicting_channel_order_does_not_cross_assign_exposure(self):
        data = fixture(
            self.path,
            '<Channel Id="Channel:1"><ExposureTime Unit="ms">40</ExposureTime></Channel>'
            '<Channel Id="Channel:0"><ExposureTime Unit="ms">90</ExposureTime></Channel>',
            {(0, 0, 0, 0): "", (0, 0, 0, 1): '<ExposureTime Unit="ms">120</ExposureTime>'},
        )
        rows = acquisition.read(data, 0, 0, [0], [0, 1])
        self.assertNotIn("exposure_ms", rows[0, 0])
        self.assertIn("顺序", rows[0, 0]["note"])
        self.assertEqual(rows[0, 1]["exposure_ms"], 120)
        self.assertIn("TimeStamps", rows[0, 1]["delta_source"])
