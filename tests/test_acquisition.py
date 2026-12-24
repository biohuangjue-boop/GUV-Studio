"""Check review data and the CSV/API contract together on synthetic inputs."""

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import tifffile
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.imaging import acquisition, czi, media


class AcquisitionReport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.stage = Path(temp.name)
        (self.stage / "results").mkdir()
        self.csv = self.stage / "results" / acquisition.CSV_FILE

    @staticmethod
    def field(key="F01"):
        return {
            "key": key,
            "channels": [{"id": 0, "name": "GFP"}],
            "pixelUm": None,
            "spatialUnit": "px",
            "timeSource": "帧号",
            "frames": [{"sourceFrame": 1, "minute": None, "objects": []}],
        }

    def roundtrip(self, *fields):
        # Review reloads the field records from JSON. No reader is available at export time.
        fields = json.loads(json.dumps(fields, allow_nan=False))
        acquisition.write_csv(self.stage, fields)
        with self.csv.open("r", encoding="utf-8-sig", newline="") as stream:
            return list(acquisition.iter_csv(stream))

    def test_scene_z_skipped_frames_and_reordered_channels_without_objects(self):
        path = self.stage / "scenes.ome.tif"
        with tifffile.TiffWriter(path, ome=True) as writer:
            for scene in (1, 2):
                # Digits encode the one-based scene, frame, channel and Z respectively.
                exposures = [int(f"{scene}{t}{c}{z}") for t in (1, 2, 3) for c in (1, 2, 3) for z in (1, 2)]
                writer.write(
                    np.zeros((3, 3, 2, 32, 32), dtype=np.uint16),
                    photometric="minisblack",
                    metadata={
                        "axes": "TCZYX",
                        "Channel": {"Name": ["GFP", "BFP", "Cy5"]},
                        "PhysicalSizeX": 0.42,
                        "PhysicalSizeY": 0.42,
                        "Plane": {"ExposureTime": exposures, "ExposureTimeUnit": ["ms"] * len(exposures)},
                    },
                )
        field = self.field()
        field.update(
            channels=[{"id": 2, "name": "Cy5"}, {"id": 0, "name": "GFP"}],
            pixelUm=0.45,
            spatialUnit="µm",
            timeSource="手动间隔",
            frames=[{"sourceFrame": t, "minute": (t - 1) * 0.5, "objects": []} for t in (1, 3)],
        )
        stack = media.TiffStack(path)
        with stack.reader:
            acquisition.attach(field, stack, {"scene": 1, "source": SimpleNamespace(z=1)})
        self.assertEqual(field["acquisition"]["scene"], 2)
        self.assertEqual(field["acquisition"]["z"], 2)
        self.assertEqual(field["frames"][1]["acquisition"]["2"]["exposure_ms"], 2332)
        self.assertEqual(field["frames"][0]["acquisition"]["0"]["exposure_ms"], 2112)
        rows = self.roundtrip(field)
        self.assertEqual(
            [(r["frame"], r["channel"], r["channel_name"], r["exposure_ms"]) for r in rows],
            [(1, 3, "Cy5", 2132), (1, 1, "GFP", 2112), (3, 3, "Cy5", 2332), (3, 1, "GFP", 2312)],
        )
        self.assertEqual([r["time_min"] for r in rows], [0, 0, 1, 1])
        for row in rows:
            self.assertEqual((row["field"], row["scene"], row["z"]), ("F01", 2, 2))
            self.assertEqual(row["bit_depth"], 16)
            self.assertEqual(row["pixel_um_x"], 0.42)
            self.assertEqual(row["applied_pixel_um"], 0.45)
            self.assertEqual(row["size_unit"], "µm")
            self.assertIsNone(row["gain"])

    def test_unsupported_input_is_optional_and_does_not_hide_other_fields(self):
        png = self.stage / "one.png"
        Image.new("L", (32, 32)).save(png)
        plan = {"scene": 0, "source": SimpleNamespace(z=0)}
        unsupported = self.field()
        acquisition.attach(unsupported, media.ImageSeries(png), plan)
        self.assertNotIn("acquisition", unsupported)
        self.assertNotIn("acquisition", unsupported["frames"][0])
        acquisition.write_csv(self.stage, [unsupported])
        self.assertFalse(self.csv.exists())

        tif = self.stage / "two.tif"
        tifffile.imwrite(tif, np.zeros((32, 32), dtype=np.uint8))
        plain = self.field("F02")
        acquisition.attach(plain, media.ImageSeries(tif), plan)
        (row,) = self.roundtrip(unsupported, plain)
        self.assertEqual((row["field"], row["source"], row["bit_depth"]), ("F02", "TIFF", 8))
        self.assertIsNone(row["exposure_ms"])
        self.assertIsNone(row["applied_pixel_um"])
        self.assertIsNone(row["time_min"])
        self.assertIn("曝光", row["note"])

    def test_partial_czi_records_no_cross_channel_fill_and_no_private_fields(self):
        dataset = Mock(spec=czi.Dataset)
        field = self.field()
        field["channels"].append({"id": 3, "name": "Cy5"})
        records = {
            (0, 0): {
                "source": "CZI",
                "gain": 0,
                "dwell_us": 2.5,
                "scan_frame_s": 1.25,
                "exposure_ms": np.nan,
                "raw_xml": "private description",
                "path": "private path",
            }
        }
        with patch("guvstudio.imaging.czi_acquisition.read", return_value=records) as read:
            acquisition.attach(field, dataset, {"scene": 2, "source": SimpleNamespace(z=4)})
        read.assert_called_once_with(dataset, 2, 4, (0,), (0, 3))
        self.assertNotIn("private", json.dumps(field))
        gfp, cy5 = self.roundtrip(field)
        self.assertEqual((gfp["gain"], gfp["dwell_us"], gfp["scan_frame_s"]), (0, 2.5, 1.25))
        self.assertIsNone(gfp["exposure_ms"])
        self.assertEqual(cy5["channel"], 4)
        self.assertIsNone(cy5["gain"])
        self.assertIsNone(cy5["dwell_us"])
        self.assertIsNone(cy5["exposure_ms"])
        self.assertTrue(cy5["note"])

    def test_unavailable_optional_metadata_leaves_measurements_intact(self):
        field = self.field()
        field["frames"][0]["objects"] = [{"id": "F01-G01", "area": 10}, {"id": "F01-G02", "area": 50}]
        with patch("guvstudio.imaging.czi_acquisition.read", side_effect=ValueError("private details")):
            acquisition.attach(field, Mock(spec=czi.Dataset), {"scene": 0, "source": SimpleNamespace(z=0)})
        self.assertEqual(
            field["frames"][0]["objects"], [{"id": "F01-G01", "area": 10}, {"id": "F01-G02", "area": 50}]
        )
        (row,) = self.roundtrip(field)
        self.assertIsNone(row["exposure_ms"])
        self.assertTrue(row["note"])
        self.assertNotIn("private", row["note"])

    def test_reader_rejects_unrelated_csv(self):
        with self.assertRaises(ValueError):
            list(acquisition.iter_csv(io.StringIO("原始帧,通道编号\n1,2\n")))
