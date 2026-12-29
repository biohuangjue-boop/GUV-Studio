"""Admission is a separate, reproducible step after computing track scores."""

import unittest

from guvstudio.selection import best_tracks, ranking_rule
from test_ranking_v2 import sample


class RankingRule(unittest.TestCase):
    def rank(self, rule, field=None, **options):
        return best_tracks.rank(
            field or sample(n=1, scene=93, gap=(), jump=False),
            top_n=rule,
            clear_only=False,
            **options,
        )

    def test_count_percentage_and_inclusive_cutoff(self):
        by_count = self.rank(19)
        by_percent = self.rank(dict(mode="percent", value=20))
        self.assertEqual(by_percent["selected"], list(range(1, 20)))
        self.assertEqual(by_count["selected"], by_percent["selected"])
        self.assertEqual(by_percent["requested"], 19)
        self.assertTrue(by_percent["selectionRule"]["boundaryTie"])
        score = by_count["rows"][0]["score"]
        for v, expected in [(score, 93), (score + 1, 0), (0, 93), (1000, 0)]:
            rule = dict(mode="score", value=v)
            result = self.rank(rule)
            self.assertIsNone(result["requested"])
            self.assertEqual(len(result["selected"]), expected)
            self.assertEqual(len(result["kept"][0]), expected)
            self.assertFalse(result["selectionRule"]["boundaryTie"])
            self.assertEqual(result["selectionRule"]["lowestSelectedScore"], score if expected else None)
            self.assertEqual(result["eligible"], 93)
            self.assertEqual([x["rank"] for x in result["rows"]], list(range(1, 94)))

    def test_after_filters_and_before_manual_edits(self):
        field = sample(n=1, scene=11, gap=(), jump=False)
        objects = field["frames"][0]["objects"]
        objects[0][20] = 10
        objects[1][8] = "身份待定"
        r = self.rank(dict(mode="percent", value=50), field, size_range=[15, 25])
        self.assertEqual((r["eligible"], r["requested"]), (9, 5))
        self.assertEqual(r["selected"], [3, 4, 5, 6, 7])
        data = list(best_tracks.audit_rows(
            field, r, False, [15, 25], None, excluded=["S_G03"], included=["S_G10"]
        ))
        self.assertTrue(all(len(row) == len(best_tracks.AUDIT_HEADERS) for row in data))
        results = {row[13]: dict(zip(best_tracks.AUDIT_HEADERS, row, strict=True)) for row in data}
        self.assertEqual(results["S_G03"]["入选"], "否")
        self.assertEqual(results["S_G03"]["自动入选"], "是")
        self.assertEqual(results["S_G03"]["排名比例(%)"], 50)
        self.assertEqual(results["S_G08"]["判定"], "超出排名比例")
        self.assertEqual(results["S_G10"]["入选"], "是")
        self.assertEqual(results["S_G10"]["自动入选"], "否")
        empty = self.rank(dict(mode="percent", value=50), field, size_range=[100, 200])
        self.assertEqual((empty["eligible"], empty["requested"], empty["selected"]), (0, 0, []))

    def test_empty_and_large_fields_and_decimal_precision(self):
        f = sample(n=1, scene=1000, gap=(), jump=False)
        for percent, n in ((0.1, 1), (2.3, 23), (50.1, 501), (100, 1000)):
            self.assertEqual(len(self.rank(dict(mode="percent", value=percent), f)["selected"]), n)
        self.assertEqual(len(self.rank(dict(mode="score", value=0), f)["selected"]), 1000)
        self.assertEqual(len(self.rank(dict(mode="percent", value=0.1))["selected"]), 1)

    def test_filter_rule_does_not_change_scores(self):
        f = sample(n=12, scene=7, gap=(2, 4), drift=2)
        def scores(rule):
            return [(row["id"], row["rank"], row["score"]) for row in self.rank(rule, f)["rows"]]
        self.assertEqual(scores(3), scores(dict(mode="score", value=850)))
        self.assertEqual(scores(3), scores(dict(mode="percent", value=22.5)))

    def test_invalid_rules_and_ambiguous_requests(self):
        for raw in [True, 0, -1, 501, "20%", {}, [], dict(mode="percentage", value=25),
                    dict(mode="score", value=0, percent=5), dict(mode="score", value=1.5),
                    dict(mode="percent", value=1.55), dict(mode="percent", value=0),
                    dict(mode="percent", value=float("nan")), dict(mode="percent", value=100.1),
                    dict(mode="score", value=-1), dict(mode="score", value=1001), dict(mode="score", value=False)]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                best_tracks.validate_limit(raw)
        self.assertIsNone(best_tracks.validate_limit(None))
        with self.assertRaises(ValueError):
            ranking_rule.from_agent(dict(top_n=10, min_score=800))
        self.assertEqual(ranking_rule.from_agent(dict(min_score=0)), {"mode": "score", "value": 0})
        self.assertEqual(ranking_rule.from_agent(dict(top_percent=1.5)), {"mode": "percent", "value": 1.5})
        self.assertEqual(ranking_rule.from_agent(dict(top_n=8)), 8)
