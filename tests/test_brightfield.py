"""Keep the structural image separate from quantitative dye channels."""

import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from guvstudio.core.models import Source
from guvstudio.imaging.brightfield import identify, measurement_name, primary_for
from guvstudio.imaging.czi import CziError
from guvstudio.imaging.intake import guess
from guvstudio.imaging.sources import quant_channels, signal_unit, tracking_channel
from guvstudio.pipeline.smart_locator import choose


def data(*names):
    return SimpleNamespace(
        channels=list(range(len(names))),
        channel_names=dict(enumerate(names)),
        path=Path("example.tif"),
        times=lambda *_: [0],
        check_plane=lambda _: SimpleNamespace(geometry=(100, 100)),
        plane=lambda _, z, t, c: c,
    )


class TestBrightfield(unittest.TestCase):
    def test_only_use_explicit_unambiguous_names(self):
        for name in ("BF", "bf_1", "Transmitted Light", "Bright-field", "明场", "透射光"):
            self.assertEqual(identify(data("EGFP", name)), 1)
        for names in (("BFP", "GFP"), ("BF", "Brightfield"), ("R", "G", "B"), ("C1",)):
            self.assertIsNone(identify(data(*names)))
        self.assertEqual(guess(data("BF", "mCherry", "AT647")), (1, 2))
        self.assertEqual(primary_for([0, 1, 2], 0, 0, 1), 2)

    def test_manual_locator_wins_and_quantitative_channels_are_unchanged(self):
        dataset = data("BF", "GFP", "AT647")
        source = Source("example.tif", 1, 2, 0, None, brightfield=0)
        self.assertEqual(tracking_channel(source), 2)
        self.assertEqual(quant_channels(dataset, source), [1, 2])
        self.assertEqual(signal_unit(dataset, source), "ADU")
        self.assertEqual(measurement_name(dataset, source, 1), "GFP")
        for invalid in (replace(source, membrane=0), replace(source, egfp=0), replace(source, brightfield=6)):
            with self.assertRaises(CziError):
                quant_channels(dataset, invalid)
        with patch("guvstudio.pipeline.smart_locator.structure", side_effect=lambda c: [0.53, 0.47, 0.30][c]):
            for fixed, expected in ((None, 0), (1, 1), (2, 2)):
                no_mem = replace(source, membrane=None, locator_channel=fixed)
                resolved, record = choose(no_mem, dataset, 0, lambda: None)
                self.assertEqual(tracking_channel(resolved), expected)
                self.assertEqual(record["selected"], expected)
                self.assertEqual(quant_channels(dataset, resolved), [1, 2])

    def test_bf_only_keeps_gray_readout(self):
        source = Source("example.tif", 0, None, 0, None, brightfield=0)
        dataset = data("BF")
        self.assertEqual(quant_channels(dataset, source), [0])
        self.assertIn("明场灰度", signal_unit(dataset, source))
        self.assertIn("明场", measurement_name(dataset, source, 0))
