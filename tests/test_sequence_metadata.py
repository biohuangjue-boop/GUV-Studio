"""Check decoding of merged scan exports without treating their RGB planes as raw OME series."""

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.imaging.czi import CziError
from guvstudio.imaging.media import (
    ImageSeries,
    _packed_ome_rgb,
    _tiff_info,
    is_single_picture,
    read_picture,
)


class MergedRGB(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "scan.tif"
        self.rgb = np.full((80, 112, 3), [19, 199, 0], dtype=np.uint8)
        self.addCleanup(_tiff_info.cache_clear)
        self.addCleanup(read_picture.cache_clear)

    def export(self, t=1, data="<TiffData/>", depth="uint24"):
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
        <OME xmlns="http://www.openmicroscopy.org/Schemas/OME/2015-01">
        <Image ID="Image:0" Name="Merged">
        <Pixels ID="Pixels:0" BigEndian="false" DimensionOrder="XYZCT" Type="{depth}"
        SizeX="112" SizeY="80" SizeT="{t}" SizeZ="1" SizeC="2">
        <Channel ID="Channel:0" SamplesPerPixel="1"/>{data}
        </Pixels></Image></OME>"""
        tifffile.imwrite(
            self.path, self.rgb, photometric="rgb", description=xml, metadata=None, compression="lzw"
        )

    def test_metadata_reuse_rgb_order_and_replaced_file(self):
        self.export()
        previous = _tiff_info.cache_info().misses
        self.assertTrue(is_single_picture(self.path))
        series = ImageSeries(self.path.parent)
        self.assertIn("合并", series.signal_note)
        self.assertEqual(series.signal_unit, "像素值")
        self.assertIsNone(series.pixel_um)
        for j in range(3):
            np.testing.assert_array_equal(series.plane(0, 0, 0, j), self.rgb[:, :, j])
        self.assertEqual(_tiff_info.cache_info().misses - previous, 1)
        tifffile.imwrite(self.path, np.zeros((3, 80, 112), np.uint16), photometric="minisblack")
        self.assertFalse(is_single_picture(self.path))
        self.assertRaises(CziError, read_picture, self.path)

    def test_single_image_shortcut_never_collapses_multifile_or_time_series(self):
        for params in [
            dict(t=2),
            dict(data='<TiffData><UUID FileName="b.tif"/></TiffData>'),
            dict(data='<TiffData PlaneCount="2"/>'),
            dict(depth="uint8"),
        ]:
            self.export(**params)
            with tifffile.TiffFile(self.path) as tif:
                self.assertFalse(_packed_ome_rgb(tif), params)

    def test_normal_rgb_stays_unmerged_and_has_three_channels(self):
        tifffile.imwrite(self.path, self.rgb, photometric="rgb")
        series = ImageSeries(self.path.parent)
        self.assertNotIn("合并", series.signal_note)
        self.assertEqual(series.channel_names, {0: "R", 1: "G", 2: "B"})
        self.assertEqual(series.plane(0, 0, 0, 1)[0, 0], 199)


if __name__ == "__main__":
    unittest.main()
