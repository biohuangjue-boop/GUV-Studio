"""Exercise calibration through the same image intake used by the desktop and agent."""

import struct
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np
import tifffile
from PIL import Image

from guvstudio.imaging import intake, media, sources


class AutoScaleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addCleanup(media._tiff_info.cache_clear)
        self.addCleanup(media.read_picture.cache_clear)
        self.enterContext(sources.isolated_readers())
        self.img = np.zeros((64, 64), dtype=np.uint16)

    def inspect(self, *paths, series=None):
        records, errors = intake.inspect_inputs(paths, series=series)
        self.assertEqual(errors, [])
        self.assertEqual(len(records), 1)
        return records[0]

    def ome(self, name, x, y, unit="µm"):
        path = self.root / name
        attrs = dict(PhysicalSizeX=x, PhysicalSizeXUnit=unit)
        if y is not None:
            attrs.update(PhysicalSizeY=y, PhysicalSizeYUnit=unit)
        tifffile.imwrite(path, self.img, ome=True, metadata=attrs)
        return path

    def test_packed_scan_single_and_sequence_reuse_metadata(self):
        paths = []
        for t in (10, 2, 1):
            xml = f"""<?xml version="1.0" encoding="UTF-8"?>
                <OME><Image ID="Image:0"><Pixels ID="Pixels:0" Type="uint24"
                DimensionOrder="XYZCT" SizeX="64" SizeY="64" SizeT="1" SizeZ="1" SizeC="2"
                PhysicalSizeX="0.620944" PhysicalSizeY="0.620944">
                <Channel ID="Channel:d0" SamplesPerPixel="1"/><TiffData/>
                <Plane TheC="0" TheT="{t}" TheZ="0"/></Pixels></Image></OME>"""
            path = self.root / f"scan{t}.TIF"
            tifffile.imwrite(
                path, np.zeros((64, 64, 3), np.uint8), photometric="rgb", description=xml, metadata=None
            )
            paths.append(path)
        before = media._tiff_info.cache_info().misses
        for info in (
            self.inspect(*paths),
            self.inspect(*paths, series=True),
            self.inspect(self.root),
            self.inspect(paths[0]),
        ):
            self.assertAlmostEqual(info.source.pixel_um, 0.620944)
            self.assertEqual(sources.spatial_unit(info.source), "µm")
            self.assertEqual(info.calibration_note, "")
        self.assertEqual(media._tiff_info.cache_info().misses - before, len(paths))

    def test_normalized_units_and_manual_override(self):
        a = self.ome("a.tif", 250, 250, unit="nm")
        b = self.ome("b.tif", 0.25, 0.25)
        c = self.root / "c.tif"
        tifffile.imwrite(c, self.img, imagej=True, resolution=(4, 4), metadata={"unit": "um"})
        source = self.inspect(a, b, c).source
        self.assertEqual(source.pixel_um, 0.25)
        self.assertEqual(sources.spatial_scale(replace(source, pixel_um=0.8)), 0.8)
        self.assertEqual(sources.spatial_unit(replace(source, pixel_um=None)), "px")
        self.assertEqual(source.pixel_um, 0.25)

    def test_missing_or_mixed_scale_never_borrows_from_a_neighbour(self):
        good = self.ome("good.tif", 0.25, 0.25)
        plain = self.root / "plain.tif"
        tifffile.imwrite(plain, self.img, resolution=(300, 300), resolutionunit="INCH")
        png = self.root / "screen.png"
        Image.new("L", (64, 64)).save(png, dpi=(300, 300))
        for p in (plain, png, self.ome("incomplete.tif", 0.25, None)):
            info = self.inspect(good, p)
            self.assertIsNone(info.source.pixel_um)
            self.assertIn("部分图片", info.calibration_note)
        self.assertIsNone(self.inspect(plain).source.pixel_um)

    def test_reimport_notices_replaced_noninitial_frame(self):
        a = self.ome("1.tif", 0.25, 0.25)
        b = self.ome("2.tif", 0.25, 0.25)
        original = self.inspect(a, b)
        self.assertEqual(original.source.pixel_um, 0.25)
        self.ome("2.tif", 0.25123, 0.25123)
        updated = self.inspect(a, b)
        self.assertNotEqual(original.revision, updated.revision)
        self.assertIn("各帧", updated.calibration_note)
        self.assertIsNone(updated.source.pixel_um)
        self.assertEqual(original.source.pixel_um, 0.25)

    def test_invalid_or_non_square_ome_still_loads_in_pixels(self):
        for i, (x, y) in enumerate(((0, 0), (-1, -1), ("NaN", "NaN"), ("bad", "bad"), (0.2, 0.4))):
            path = self.ome(f"invalid{i}.tif", x, y)
            for series in (True, None):
                with sources.isolated_readers():
                    info = self.inspect(path, series=series)
                self.assertIsNone(info.source.pixel_um)
                self.assertTrue(info.calibration_note)
                self.assertEqual(sources.spatial_unit(info.source), "px")

    def test_multiscene_conflict_is_not_a_single_scale(self):
        path = self.root / "fields.ome.tif"
        with tifffile.TiffWriter(path, ome=True) as writer:
            for value in (0.2, 0.21):
                writer.write(self.img, metadata=dict(PhysicalSizeX=value, PhysicalSizeY=value))
        info = self.inspect(path)
        self.assertEqual(len(info.scenes), 2)
        self.assertIsNone(info.source.pixel_um)
        self.assertIn("各视野", info.calibration_note)

    def test_czi_needs_two_positive_plausibly_equal_axes(self):
        for i, (x, y, expected) in enumerate(
            [
                ("2e-7", "2e-7", 0.2),
                ("2e-7", "", None),
                ("nan", "nan", None),
                ("invalid", "2e-7", None),
                ("2e-7", "3e-7", None),
            ]
        ):
            path = self.root / f"field{i}.czi"
            # Only enough XML and directory data to inspect the source. No pixels needed.
            xml = f"""<Metadata><Scaling><Items><Distance Id="X"><Value>{x}</Value></Distance>
            <Distance Id="Y"><Value>{y}</Value></Distance></Items></Scaling></Metadata>""".encode()
            with path.open("wb") as stream:
                stream.write(b"ZISRAWFILE")
                stream.seek(80)
                stream.write(struct.pack("<iqqiq", 0, 2048, 256, 0, 0))
                stream.seek(256 + 32)
                stream.write(struct.pack("<i", len(xml)))
                stream.seek(256 + 288)
                stream.write(xml)
                stream.seek(2048 + 32)
                stream.write(struct.pack("<i", 1))
                stream.seek(2048 + 160)
                stream.write(b"DV" + bytes(26) + struct.pack("<i", 2))
                for axis in (b"X", b"Y"):
                    stream.write(struct.pack("<4siifi", axis, 0, 64, 0.0, 64))
            info = self.inspect(path)
            if expected is None:
                self.assertIsNone(info.source.pixel_um)
                self.assertTrue(info.calibration_note)
            else:
                self.assertAlmostEqual(info.source.pixel_um, expected)
                self.assertEqual(info.calibration_note, "")
