"""Regressions for ranked fixed rosters, including cross-runtime score reproduction."""

import json
import math
import shutil
import subprocess
import unittest
from pathlib import Path

from guvstudio.selection import best_tracks as ranking
from guvstudio.selection import quality


def sample(n=20, *, scene=2, gap=(10,), jump=True, drift=0, scale=1):
    frames = []
    for t in range(1, n + 1):
        objects = []
        for i in range(1, scene + 1):
            if i == 1 and t in gap:
                continue
            row = [None] * 25
            offset = 24 if i == 2 and jump and t > n // 2 else 0
            row[:3] = [f"S_G{i:02d}", 80 * i + t * drift + offset, 100]
            row[19:21] = [math.pi * (10 * scale) ** 2, 20 * scale]
            row[23] = 20 * scale
            row[24] = dict(keep=True, edgeCoverage=0.95, gapFraction=0.05, reasons=[])
            objects.append(row)
        frames.append(dict(sourceFrame=t, objects=objects))
    return dict(
        key="S",
        label="series",
        smartSizeRange=[0, 0],
        spatialUnit="px" if scale == 1 else "µm",
        pixelScale=scale,
        frames=frames,
    )


def choose(field, profile=None):
    return ranking.rank(field, top_n=1, clear_only=True, quality=profile)


def rows(result):
    return {r["id"]: r for r in result["rows"]}


class Ranking(unittest.TestCase):
    def test_isolated_missing_observation_vs_discontinuous_identity(self):
        field = sample()
        result = choose(field)
        a, b = rows(result).values()
        self.assertEqual(result["selected"], [1])
        self.assertLess(a["legacyScore"], b["legacyScore"])
        self.assertEqual(
            (a["goodFrames"], a["longestRun"], a["continuityRun"], a["adjacentPairs"]), (19, 10, 19, 17)
        )
        self.assertEqual(a["bridgedGaps"], 1)
        self.assertEqual(b["jumpCount"], 1)
        self.assertEqual(b["riskPermille"], 160)
        self.assertEqual(result["kept"][9], [])
        self.assertEqual(sum(map(len, result["kept"])), 19)
        exported = list(ranking.audit_rows(field, result, True, [0, 0], None))
        self.assertEqual(len(exported[0]), len(ranking.AUDIT_HEADERS))
        self.assertEqual(result["version"], quality.method(ranking.METHOD)["version"])

    def test_missing_is_not_rejected_and_never_fills_gaps(self):
        for why in (
            "overlap",
            "pending",
            "missing_size",
            "shift",
            "size",
            "lost_twice",
            "omitted_frame",
            "tail",
        ):
            f = sample(gap=() if why in {"overlap", "pending"} else (10,))
            mid = f["frames"][9]["objects"][0]
            right = f["frames"][10]["objects"][0]
            if why == "overlap":
                mid[24].update(keep=False, reasons=["overlap"])
            elif why == "pending":
                mid[8] = "身份待定"
            elif why == "missing_size":
                right[19] = None
            elif why == "shift":
                right[1] += 20
            elif why == "size":
                right[20] *= 1.5
            elif why == "lost_twice":
                f["frames"][10]["objects"].pop(0)
            elif why == "omitted_frame":
                del f["frames"][9]
            else:
                f["frames"] = f["frames"][:11]
            a = rows(choose(f))[1]
            self.assertEqual(a["bridgedGaps"], 0, why)
            self.assertEqual(a["continuityRun"], a["longestRun"], why)
            if why == "shift":
                self.assertEqual(a["jumpCount"], 1)
                self.assertLess(a["score"], a["legacyScore"])
            else:
                self.assertEqual(a["legacyScore"], a["score"], why)

    def test_measured_growth_fading_and_steady_translation(self):
        f = sample(scene=1, jump=False, gap=())
        for i, frame in enumerate(f["frames"]):
            o = frame["objects"][0]
            o[1] += i * 15
            o[20] = o[23] = 20 + i
            o[19] = math.pi * o[20] ** 2 / 4
            o[5] = 65535 / (i + 1)
        a = rows(choose(f))[1]
        self.assertEqual(a["riskPermille"], 0)
        self.assertEqual(a["legacyScore"], a["score"])
        self.assertEqual(a["identityScore"], 1000)

    def test_gates_weights_and_registered_drift(self):
        f = sample(scene=7, scale=0.35)
        moved = sample(scene=7, scale=0.35, drift=20)
        self.assertEqual(choose(f), choose(moved))
        self.assertEqual(rows(choose(moved))[1]["bridgedGaps"], 1)
        self.assertEqual(rows(choose(moved))[2]["jumpCount"], 1)
        self.assertEqual(rows(choose(moved))[3]["jumpCount"], 0)
        # When one of five tracks disappears, field drift cannot be estimated for two steps.
        sparse = sample(scene=5, drift=12, jump=False)
        self.assertFalse(any(r["jumpCount"] for r in choose(sparse)["rows"]))
        f = sample()
        limited = choose(f, dict(quality.DEFAULT, minimumCoverage=100))
        self.assertEqual(limited["selected"], [2])
        self.assertEqual(rows(limited)[1]["reason"], "short")
        for frame in f["frames"]:
            frame["objects"][-1][24]["edgeCoverage"] = 1
        self.assertEqual(choose(f, dict(quality.DEFAULT, tracking=0))["selected"], [2])

    def test_gap_positions_and_continuous_control(self):
        for n in (20, 40, 80):
            for t in range(3, n - 1):
                result = choose(sample(n=n, gap=(t,)))
                by_id = rows(result)
                self.assertLess(by_id[1]["legacyScore"], by_id[2]["legacyScore"])
                self.assertEqual(result["selected"], [1])
                self.assertEqual(choose(sample(n=n, gap=(t,), jump=False))["selected"], [2])

    @unittest.skipUnless(shutil.which("node"), "Node.js required for cross-runtime checks")
    def test_js_python_parity(self):
        fields = [
            sample(),
            sample(scene=5, drift=12, jump=False),
            sample(n=4, gap=()),
            sample(n=37, gap=(5, 9, 28)),
            sample(scene=7, drift=18, scale=0.31),
        ]
        fields[-1]["frames"][14]["objects"][2][1] += 40
        fields.append(sample(n=1, gap=(), jump=False))
        fields.append(sample(n=6, gap=(1, 2, 4, 5)))
        for fr in fields[-1]["frames"]:
            o = fr["objects"][-1]
            o[24].update(edgeCoverage=0.13, gapFraction=0.76)
            o[19] = o[20] = o[23] = None
        cases = [
            dict(field=f, profile=p)
            for f in fields
            for p in (
                None,
                dict(quality.DEFAULT, tracking=80, edge=15, measurement=5),
                dict(quality.DEFAULT, minimumCoverage=99),
            )
        ]
        src = """
        global.window=global;
        require('./viewer/quality_controls.js');
        require('./viewer/ranking_rule.js');
        require('./viewer/reliable_tracks.js');
        const cases=JSON.parse(require('fs').readFileSync(0,'utf8'));
        console.log(JSON.stringify(cases.map(({field:f,profile:p})=>{
          const ids=GUVReliable.idsFrom(f);
          return GUVReliable.rank(f,ids,[0,0],true,null,1,"standard",null,p).rows;
        })));
        """
        results = json.loads(
            subprocess.check_output(
                ["node", "-e", src],
                input=json.dumps(cases).encode(),
                cwd=Path(__file__).resolve().parents[1],
                timeout=20,
            )
        )
        for case, observed in zip(cases, results, strict=True):
            expected = choose(**case)["rows"]
            for a, b in zip(expected, observed, strict=True):
                for k in (
                    "id",
                    "score",
                    "identityScore",
                    "boundaryScore",
                    "jumpCount",
                    "motionOutliers",
                    "continuityRun",
                    "bridgedGaps",
                    "legacyScore",
                    "riskPermille",
                    "reason",
                    "rank",
                    "selected",
                ):
                    self.assertEqual(a[k], b[k], (k, a["id"]))

    def test_only_rank_and_explicit_filters_limit_the_roster(self):
        f = sample(n=1, scene=73, gap=(), jump=False)
        obs = f["frames"][0]["objects"]
        for o in obs:
            o[24].update(keep=False, reasons=["weak_edge"], edgeCoverage=0.06, gapFraction=0.85)
        obs[69][24] = None
        obs[69][23] = obs[69][19] = obs[69][20] = None
        obs[72][8] = "身份待定"
        ranked = ranking.rank(f, top_n=70, clear_only=False)
        self.assertEqual(ranked["eligible"], 72)
        self.assertEqual(len(ranked["selected"]), 70)
        self.assertEqual(ranked["minimumFrames"], 1)
        self.assertEqual(rows(ranked)[73]["reason"], "provisional")
        self.assertTrue(rows(ranked)[70]["eligible"])
        self.assertEqual(rows(ranked)[70]["score"], 0)
        self.assertEqual(rows(ranked)[70]["rank"], 72)
        self.assertTrue(all(r["score"] == r["boundaryScore"] for r in ranked["rows"]))
        self.assertEqual(choose(f)["eligible"], 0)
        limited = ranking.rank(f, top_n=72, clear_only=False, size_range=[10, 30])
        self.assertEqual(rows(limited)[70]["reason"], "outside_size")
        self.assertEqual(len(limited["selected"]), 71)
        audit = list(ranking.audit_rows(f, ranked, False, [0, 0], None))
        self.assertEqual(len(audit), 73)
        first = dict(zip(ranking.AUDIT_HEADERS, audit[0], strict=True))
        self.assertEqual(first["本视野可排名编号数"], 72)
        self.assertEqual(first["自动入选编号数"], 70)
        self.assertEqual(first["综合分(千分)"], ranked["rows"][0]["score"])

    def test_one_sparse_id_with_zero_measurements_is_rankable_without_a_gate(self):
        f = sample(n=10, scene=1, gap=range(1, 10))
        row = f["frames"][-1]["objects"][0]
        row[19] = row[20] = row[23] = None
        row[24].update(edgeCoverage=None, gapFraction=None, keep=False, reasons=["overlap"])
        def run(**kw):
            return ranking.rank(f, clear_only=False, top_n=70, **kw)
        result = run()
        self.assertEqual(result["selected"], [1])
        self.assertEqual(result["kept"], [[]] * 9 + [[0]])
        self.assertEqual(rows(result)[1]["boundaryScore"], 0)
        self.assertEqual(rows(result)[1]["adjacentPairs"], 0)
        self.assertEqual(rows(run(quality=dict(quality.DEFAULT, minimumCoverage=11)))[1]["reason"], "short")
        self.assertEqual(rows(run(quality=dict(quality.DEFAULT, minimumMeasured=1)))[1]["reason"], "measurement")
        self.assertEqual(rows(run(stability="balanced"))[1]["reason"], "stability")
        self.assertEqual(rows(run(reference_frame=2))[1]["reason"], "no_reference")
        self.assertEqual(run(reference_frame=10)["selected"], [1])

    def test_old_bundled_limits_and_explicit_user_limits_are_distinct(self):
        old = dict(quality.DEFAULT, minimumCoverage=50)
        data = dict(quality=old, rankingVersion=3)
        self.assertEqual(quality.from_config(data), quality.DEFAULT)
        self.assertEqual(old["minimumCoverage"], 50)
        self.assertEqual(quality.from_config(dict(data, qualityVersion=4)), old)
        custom = dict(old, minimumCoverage=52)
        self.assertEqual(quality.from_config(dict(data, quality=custom)), custom)
        self.assertEqual(quality.minimum_frames(quality.DEFAULT, 300), 1)
