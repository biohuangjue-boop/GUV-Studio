"""Resolved membranes, nearby candidates, and original saved shape decisions."""

import json
import shutil
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from guvstudio.core.geometry import SIDE
from guvstudio.selection import clear_rules, shape_quality

RADII = (6, 9, 14, 22, 32, 48, 64, 80, 100, 125, 160, 200)
LEVELS = ("relaxed", "standard", "strict")


def rings(r, *, factor=None, split=False, scale=1.0, baseline=0, aspect=1.0, gap=0, sigma=1):
    """An intensity ridge in native pixels, optionally another at factor × diameter."""
    c = int(1.8 * r) + 8
    shift = 2 * r * factor if factor else 0
    yy, xx = np.indices((2 * c + 1, 2 * c + 1 + int(np.ceil(shift))), dtype="float32")
    xx -= c
    yy -= c
    distance = np.hypot(xx / np.sqrt(aspect), yy * np.sqrt(aspect))
    ring = np.exp(-0.5 * ((distance - r) / sigma) ** 2)
    objs = [dict(x=c, y=c, r=r, contactSplit=split)]
    if factor:
        other = np.exp(-0.5 * ((np.hypot(xx - shift, yy) - r) / sigma) ** 2)
        ring = np.maximum(ring, other)
        objs.append(dict(x=c + shift, y=c, r=r, contactSplit=split))
    if gap:
        ring[np.abs(np.degrees(np.arctan2(yy, xx))) < gap / 2] = 0
    return np.float32(baseline + scale * ring), objs


def assess(*args, **kwargs):
    return shape_quality.assess_frame(*rings(*args, **kwargs), SIDE, 1)


class ClearV2(unittest.TestCase):
    def test_resolved_rings_at_different_scales_and_brightness(self):
        for r in RADII:
            for scale, baseline in [(0.1, 0), (100, 3000), (-1, 1)]:
                with self.subTest(radius=r, scale=scale):
                    row = assess(r, scale=scale, baseline=baseline)[0]
                    self.assertTrue(row["keep"], row)

    def test_contact_requires_individual_resolved_boundary_not_detector_flag(self):
        for r in (10, 16, 25, 40, 60, 100):
            p, objects = rings(r, factor=1, split=True)
            before = deepcopy(objects)
            rows = shape_quality.assess_frame(p, objects, SIDE, 1)
            self.assertEqual(before, objects)
            for row in rows:
                self.assertTrue(row["keep"], row)
                self.assertIn("contactSupport", row)
            self.assertEqual(
                shape_quality.assess_frame(p, objects[:1], SIDE, 1, neighbours=objects[1:]), rows[:1]
            )
            unresolved = assess(r, factor=1, gap=40)[0]
            self.assertIn("contact_boundary", unresolved["reasons"])
            self.assertFalse(unresolved["keep"])
            self.assertTrue(assess(r, gap=40)[0]["keep"])

    def test_overlap_symmetric_and_hard_failures_stay_rejected(self):
        for r in (10, 16, 25, 40, 60, 100):
            p, objects = rings(r, factor=0.8)
            rows = shape_quality.assess_frame(p, objects, SIDE, 1)
            self.assertEqual(rows, shape_quality.assess_frame(p, objects[::-1], SIDE, 1)[::-1])
            for row in rows:
                self.assertIn("overlap", row["reasons"])
                self.assertFalse(clear_rules.evaluate(row, "relaxed")["keep"])
            self.assertFalse(assess(r, aspect=1.55)[0]["keep"])
            self.assertFalse(assess(r, gap=105)[0]["keep"])
        rng = np.random.default_rng(17)
        for r in (10, 40, 120):
            img, objects = rings(r)
            for raw in (np.zeros_like(img), rng.normal(size=img.shape).astype("float32")):
                self.assertFalse(shape_quality.assess_frame(raw, objects, SIDE, 1)[0]["keep"])

    def test_new_and_historical_evidence_has_nested_decisions(self):
        old = dict(keep=False, reasons=["contact_split"], edgeCoverage=1, gapFraction=0, radialSpread=0.03)
        for level in LEVELS:
            self.assertFalse(clear_rules.evaluate(old, level)["keep"])
        for row in cases():
            before = deepcopy(row)
            decisions = [clear_rules.evaluate(row, level)["keep"] for level in LEVELS]
            self.assertEqual(decisions, sorted(decisions, reverse=True), row)
            self.assertEqual(before, row)
        self.assertEqual(
            [clear_rules.evaluate(assess(25, factor=1, gap=20)[0], l)["keep"] for l in LEVELS],
            [True, True, False],
        )

    @unittest.skipUnless(shutil.which("node"), "Optional Node.js review parity test")
    def test_javascript_parity(self):
        rows = list(cases())
        script = """
        global.window={};
        require('./viewer/clear_rules.js');
        const samples=JSON.parse(require('fs').readFileSync(0, 'utf8'));
        const out=samples.map(q=>['relaxed','standard','strict'].map(level=>window.GUVStrict.evaluate(q,level)));
        process.stdout.write(JSON.stringify(out));
        """
        value = subprocess.check_output(
            ["node", "-e", script], cwd=ROOT, input=json.dumps(rows).encode("utf8"), timeout=20
        )
        self.assertEqual(json.loads(value), [[clear_rules.evaluate(row, l) for l in LEVELS] for row in rows])


def cases():
    for r in (10, 25, 55, 100):
        for gap in (0, 20, 35, 50, 65, 90):
            yield from assess(r, factor=1, gap=gap, split=True)
        yield from assess(r, factor=0.8)
        yield from assess(r, aspect=1.5)
    yield dict(keep=False, reasons=["contact_split"], edgeCoverage=0.98, gapFraction=0.02, radialSpread=0.02)
    yield dict(keep=False, reasons=["open_arc"], edgeCoverage=0.79, gapFraction=0.21, radialSpread=0.09)
    yield dict(
        keep=False,
        reasons=["contact_boundary"],
        edgeCoverage=0.85,
        gapFraction=0.15,
        radialSpread=0.14,
        contactVersion=2,
        contactSupport=0.58,
    )


if __name__ == "__main__":
    unittest.main()
