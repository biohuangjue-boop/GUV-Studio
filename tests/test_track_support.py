"""Filtering must not create a measurement or weaken the reference-frame gate."""

from copy import deepcopy
from unittest import TestCase

from guvstudio.selection.best_tracks import rank
from guvstudio.selection.track_stability import evaluate


def field(n=1):
    frames = []
    for j in range(n + 2):
        weak = 0 < j < n + 1
        o = [None] * 28
        o[0:3] = ["01_00_G01", 25 + j, 37]
        o[19:25] = [
            78.54, 10, None, "原图实测", 10,
            dict(keep=not weak, reasons=["weak_edge"] if weak else [], edgeCoverage=0.7 if weak else 0.86,
                 gapFraction=0.1, radialSpread=0.08),
        ]
        o[27] = [31.42, 10.1, 9.99, 1.011, 0.96, 0.98]
        frames.append(dict(objects=[o], sourceFrame=j + 1))
    return dict(frames=frames, key="01_00", pixelScale=0.5, spatialUnit="µm", smartSizeRange=[0, 0])


class TrackSupportTests(TestCase):
    def test_all_observed_no_mutation(self):
        for n in (1, 2, 3):
            f = field(n)
            before = deepcopy(f)
            self.assertFalse(any(evaluate(f, "balanced")["kept"]))
            result = evaluate(f, "trajectory")
            self.assertEqual(result["kept"], [[0]] * (n + 2))
            self.assertEqual(result["reasons"][1:-1], [["track_support"]] * n)
            self.assertEqual(f, before)
        self.assertFalse(any(evaluate(field(4), "trajectory")["kept"]))

    def test_no_support_if_ambiguous_or_risky(self):
        for idx, val in (
            (0, "01_00_G02"), (8, "身份待定"), (1, 65), (20, 15), (19, None), (22, "拟合"),
            (27, None), (27, [31, 10, 10, 1.01, 0.93, 0.95]),
        ):
            f = field()
            f["frames"][1]["objects"][0][idx] = val
            self.assertFalse(any(evaluate(f, "trajectory")["kept"]), idx)
        for q in (dict(contact="与邻球接触"), dict(reasons=["weak_edge", "overlap"]),
                  dict(edgeCoverage=0.5), dict(gapFraction=None), dict(radialSpread=0.3)):
            f = field()
            f["frames"][1]["objects"][0][24].update(q)
            self.assertFalse(any(evaluate(f, "trajectory")["kept"]))
        self.assertFalse(any(evaluate(field(), "trajectory", clear_strictness="strict")["kept"]))

    def test_gap_and_forward_window(self):
        f = field()
        f["frames"][1]["objects"] = []
        self.assertFalse(any(evaluate(f, "trajectory")["kept"]))
        f = field()
        f["frames"][-1]["sourceFrame"] = 5
        self.assertFalse(any(evaluate(f, "trajectory")["kept"]))
        f = field()
        f["frames"].pop(0)
        self.assertFalse(any(evaluate(f, "trajectory")["kept"]))

    def test_ranking_uses_support_but_no_weak_seed(self):
        def kept(t):
            return rank(field(), top_n=1, clear_only=True, stability="trajectory", reference_frame=t)["kept"]
        self.assertEqual(kept(None), [[0], [0], [0]])
        self.assertEqual(kept(1), [[0], [0], [0]])
        self.assertFalse(any(kept(2)))
