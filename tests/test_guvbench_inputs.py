"""Independent validation of the input annotations, channel layout and visibility."""

import csv
import tempfile
import unittest
from pathlib import Path

import numpy as np
import tifffile

from tools.guvbench import SCALE, H, T, W, generate, synth


class InputTests(unittest.TestCase):
    def test_projected_overlap_preserves_both_identities(self):
        _, bits, coords = synth("cross", 1201)
        self.assertTrue(np.any(bits & (bits - np.uint32(1))))
        for frame, number, visible, shape, x, y, area, radius, _ in coords:
            mask = (bits[frame - 1] & (1 << (number - 1))) != 0
            self.assertTrue(visible)
            self.assertEqual(int(mask.sum()), area)
            self.assertAlmostEqual(radius, np.sqrt(area / np.pi), places=4)

    def test_ome_roundtrip_and_known_gaps(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            generate(path, "gaps", 1201)
            with tifffile.TiffFile(path / "input.ome.tif") as tif:
                self.assertEqual(tif.series[0].axes, "TCYX")
                self.assertIn(f'PhysicalSizeX="{SCALE}"', tif.ome_metadata)
                actual = tif.asarray()
            self.assertEqual(actual.shape, (T, 2, H, W))
            source, bits, coords = synth("gaps", 1201)
            self.assertTrue(np.array_equal(actual, source))
            with (path / "truth.csv").open(encoding="utf-8-sig") as handle:
                table = list(csv.DictReader(handle))
            self.assertEqual(len(table), len(coords))
            self.assertTrue(any(not r[2] for r in coords))
            for t, ident, visible, *_ in coords:
                self.assertEqual(bool(visible), bool(np.any(bits[t - 1] & (1 << (ident - 1)))))

    def test_fading_does_not_change_identity_or_membrane_presence(self):
        images, _, coords = synth("fade", 1201)
        self.assertEqual({x[1] for x in coords if x[0] == 1}, {x[1] for x in coords if x[0] == T})
        self.assertTrue(all(x[8] == 0 and x[2] for x in coords if x[0] == T))
        self.assertGreater(images[-1, 0].max(), 2500)
        self.assertLess(images[-1, 1].max(), 600)
