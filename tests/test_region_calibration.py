"""Membrane suggestions in desktop review and their applied evidence."""

import json
import os
import sys
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.api import analyze, apply, load_project
from guvstudio.imaging.intake import inspect_inputs
from guvstudio.library.results import inspect_result
from guvstudio.project.manifest import REVIEW
from guvstudio.review.region_calibration import audit, calibrate, different_fields
from guvstudio.review.session import DesktopReviewServer


class Calibration(unittest.TestCase):
    def test_single_reference_rejects_empty_and_marks_the_representative(self):
        from unittest.mock import Mock

        contours = Mock()
        contours.index = {str(i): i for i in range(6)}
        contours.objects = [(None, dict(poly=True))] * 6
        contours.aperture.return_value = (None, [(None, None, "")] * 2)

        def choose(widths):
            def fake(raw, contours, key):
                w = widths[int(key)]
                return dict(ok=bool(w), widths=[w, 0, 2], support=10 if key == "2" else 8, reason="weak")

            with patch("guvstudio.measurement.membrane_profile.infer", fake):
                return calibrate(None, contours, "0", "reference")

        self.assertFalse(choose([0] * 6)["ok"])
        one = choose([0, 0, 0, 0, 2, 0])
        self.assertEqual((one["scope"], one["accepted"], one["examined"]), ("reference", 1, 6))
        self.assertEqual(one["representative"], "4")
        self.assertNotIn("acceptedIds", one)
        result = choose([1, 2, 3, 9, 0, 0])
        self.assertEqual(result["representative"], "2")
        self.assertEqual(result["widths"], [3, 0, 2])
        self.assertEqual(choose([1, 3, 7, 3, 0, 0])["representative"], "1")

    def test_warn_about_different_reference_edges_and_scales(self):
        a = dict(key="A", outlineMethod="ridge", areaBoundary="follow", pixelScale=0.15)
        b = dict(a, key="B", outlineMethod="gradient")
        c = dict(a, key="C", areaBoundary="ridge", outlineMethod="gradient")
        d = dict(a, key="D", pixelScale=0.5)
        self.assertEqual(different_fields([a, b, c, d], a), 2)
        self.assertEqual(different_fields([a], a), 0)

    def test_consensus_refuses_divergent_bands_and_underpowered_sample(self):
        from unittest.mock import Mock

        contours = Mock()
        contours.index = {str(i): i for i in range(6)}
        contours.objects = [(None, dict(poly=True))] * 6
        contours.aperture.return_value = (None, [(None, None, "")] * 2)

        def choose(keys):
            def fake(raw, contours, key):
                width = keys[int(key)]
                return dict(ok=bool(width), widths=[width, width, 1], reason="weak")

            with patch("guvstudio.measurement.membrane_profile.infer", fake):
                return calibrate(None, contours, "0", "frame")

        for values in [[2, 2, 0, 0, 0, 0], [1, 1, 1, 6, 6, 6], [0] * 6]:
            self.assertFalse(choose(values)["ok"])
        result = choose([2, 2, 2, 2.5, 7, 0])
        self.assertEqual(result["acceptedIds"], ["0", "1", "2", "3"])
        self.assertEqual(result["widths"], [2, 2, 1])

    def test_desktop_calibrate_apply_confirm_and_manual_reset(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(root / "settings"))
        env.start()
        self.addCleanup(env.stop)
        y, x = np.indices((420, 560))
        paths = []
        for t in range(3):
            img = np.full(x.shape, 800.0)
            for a, b, r in [
                (84, 90, 48),
                (262, 101, 65),
                (451, 94, 56),
                (105, 299, 75),
                (288, 294, 56),
                (474, 310, 49),
            ]:
                d = r - np.hypot(x - a - t, y - b)
                img += 4200 * np.exp(-0.5 * (d / 1.85) ** 2) + (d > 0) * (300 - 50 * t)
            img += np.random.default_rng(120 + t).normal(0, 24, x.shape)
            paths.append(root / f"frame{t}.png")
            cv2.imencode(".png", np.uint16(img))[1].tofile(paths[-1])
        sources, errors = inspect_inputs(paths, series=True)
        self.assertFalse(errors)
        project = analyze(
            [sources[0].source], {"px": [0, 0]}, root, workers=1, clear_only=False, stability="off"
        )
        server = DesktopReviewServer()
        self.addCleanup(server.close)
        url = urlsplit(server._url(project, REVIEW))
        original = load_project(project)
        field = original.fields[0]
        body = dict(
            field=field["key"], frame=1, id=field["frames"][0]["objects"][0][0], channel=0, scope="frame"
        )

        def post(route, data, status=200):
            conn = HTTPConnection(url.hostname, url.port, timeout=10)
            try:
                path = url.path.rsplit("/", 1)[0] + "/review-api/" + route
                conn.request(
                    "POST",
                    path,
                    json.dumps(data),
                    {"Origin": server.origin, "Content-Type": "application/json"},
                )
                res = conn.getresponse()
                answer = json.loads(res.read())
                self.assertEqual(res.status, status, answer)
                return answer
            finally:
                conn.close()

        for bad in [dict(scope="auto"), dict(channel=5), dict(frame=1.5), dict(id="missing")]:
            post("region-profile", dict(body, **bad), 422)
        query = dict(field=field["key"], channel=0, scope="fields", fallback=[1.5] * 3, adaptive=True)
        for bad in [dict(fields={}), dict(adaptive=1), dict(fallback=[0, 0, 1]), dict(channel=5)]:
            post("region-profile", dict(query, **bad), 422)
        field_estimate = post("region-profile", query)
        self.assertTrue(field_estimate["ok"])
        self.assertEqual(field_estimate["fields"][field["key"]]["scope"], "frame")
        self.assertGreater(len(field_estimate["fields"][field["key"]]["profile"]), 2)
        self.assertNotIn("token", field_estimate)
        suggestion = post("region-profile", body)
        self.assertTrue(suggestion["ok"])
        self.assertGreaterEqual(suggestion["accepted"], 3)
        fallback = post("region-profile", dict(body, scope="reference"))
        self.assertEqual(fallback["scope"], "reference")
        self.assertTrue(fallback["ok"])
        self.assertIn(fallback["representative"], {o[0] for o in field["frames"][0]["objects"]})
        self.assertEqual(suggestion["differentFields"], 0)
        suggestion = post("region-profile", body)
        requested = dict(
            action="full",
            ranges={"px": [0, 0]},
            trackingFit="recommended",
            clearOnly=False,
            trialFrames=None,
            stability="off",
            workers=1,
            regionWidths=suggestion["widths"],
        )
        token = suggestion["token"]
        post("apply", dict(requested, regionProfileToken="expired"), 400)
        post("apply", dict(requested, regionProfileToken=token, regionWidths=[1, 1, 1]), 400)
        post("apply", dict(requested, regionProfileToken=token), 202)
        server.worker.join(30)
        state = server.by_root[Path(project).resolve()]
        self.assertIsNotNone(state.output, state.status)
        result = load_project(state.output)

        def pairs(f):
            return {
                o[0]
                for o in f["frames"][0]["objects"]
                if o[19] is not None and all(o[25]["0"][i] is not None for i in (0, 5))
            }

        old, new = pairs(field), pairs(result.fields[0])
        counts = suggestion["coverage"]
        self.assertEqual(
            [counts[k] for k in ("before", "after", "lost", "gained")],
            [len(old), len(new), len(old - new), len(new - old)],
        )
        proof = audit({}, requested["regionWidths"], suggestion)
        self.assertNotIn("token", proof)
        self.assertNotIn("profile", proof)
        self.assertEqual(result.study["simpleAnalysis"]["regionCalibration"], proof)
        self.assertNotIn("regionCalibration", load_project(project).study["simpleAnalysis"])
        for before, after in zip(original.fields[0]["frames"], result.fields[0]["frames"], strict=True):
            self.assertEqual([r[:25] for r in before["objects"]], [r[:25] for r in after["objects"]])
            self.assertNotEqual([r[25] for r in before["objects"]], [r[25] for r in after["objects"]])
        final = apply(state.output, dict(action="confirm"))
        self.assertEqual(inspect_result(final)["parameters"]["regionCalibration"], proof)
        reset = apply(state.output, dict(requested, regionWidths=[1.5] * 3))
        self.assertNotIn("regionCalibration", load_project(reset).study["simpleAnalysis"])

        calibrated = load_project(
            apply(
                project, dict(requested, regionWidths=[1.5] * 3, regionPolicy=field_estimate["regionPolicy"])
            )
        )
        expected = field_estimate["fields"][field["key"]]
        actual = calibrated.fields[0]["regionFluorescence"]
        self.assertEqual(actual["calibration"], {k: v for k, v in expected.items() if k != "coverage"})
        from guvstudio.agent.results import _agent_region

        compact = _agent_region(actual)["calibration"]
        self.assertNotIn("profile", compact)
        self.assertEqual(compact["channel"], 1)
        self.assertEqual(actual["calibration"]["profile"], expected["profile"])
        self.assertTrue(actual["adaptive"])
        self.assertEqual([actual[k] for k in ("inwardPx", "outwardPx", "gapPx")], expected["widths"])
        self.assertNotIn("regionCalibration", calibrated.study["simpleAnalysis"])


if __name__ == "__main__":
    unittest.main()
