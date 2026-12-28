import json
import unittest

import numpy as np

from guvstudio.measurement.shape_clusters import ASSIGNMENT_NOTES, classify, classify_with_evidence


class ShapeClusterTests(unittest.TestCase):
    def test_decision_notes_are_attached_to_original_observations(self):
        mixed = [(1.0, 0.89, 0.99)] * 20 + [(3.5, 0.55, 0.985)] * 15 + [(1.07, 0.754, 0.95)] * 10
        mixed.insert(14, None)
        labels, info, records = classify_with_evidence(mixed)
        self.assertEqual((labels, info), classify(mixed))
        self.assertEqual(records[14], (None, "missing"))
        self.assertEqual(len(records), len(labels))
        for label, (group, note) in zip(labels, records, strict=True):
            self.assertIn(note, ASSIGNMENT_NOTES)
            if note == "group":
                self.assertEqual(info["clusters"][group - 1]["label"], label)
        few = classify_with_evidence([None, (1, 1, 1)])
        self.assertEqual(few[2], [(None, "missing"), (None, "insufficient")])

    def test_single_population_does_not_force_a_split(self):
        ball = [(1 + i / 500, 0.90 + i / 500, 0.97) for i in range(20)]
        for feature, name in [(ball, "近圆型"), ([(2.1, 0.75, 0.94)] * 20, "杆状型")]:
            with self.subTest(name=name):
                labels, info = classify(feature)
                self.assertEqual(set(labels), {name})
                self.assertEqual(len(info["clusters"]), 1)
                self.assertEqual(info["counts"][name], len(labels))

    def test_nonfinite_or_missing_features_are_unclassified(self):
        bad = [None, (), (1, None, 0.8), (np.inf, 0.5, 1), (1, np.nan, 1)]
        bad.extend([(1, 1, 0), (0.5, 0.6, 0.7), (1, 1.5, 1)])
        features = [(1, 0.92, 1)] * 10 + bad
        labels, info = classify(features)
        self.assertEqual(labels[:10], ["近圆型"] * 10)
        self.assertEqual(labels[10:], ["未分类"] * len(bad))
        self.assertEqual(info["invalid_count"], len(bad))
        self.assertEqual(info["counts"]["未分类"], len(bad))
        self.assertEqual(info, json.loads(json.dumps(info, allow_nan=False)))

    def test_small_or_empty_input(self):
        for size in range(6):
            labels, info = classify([(1, 1, 1)] * size)
            self.assertEqual(labels, ["未分类"] * size)
            self.assertEqual(info["valid_count"], size)
            self.assertEqual(info["status"], "insufficient")
            self.assertEqual(info["clusters"], [])

    def test_mixed_shapes_and_permutation_invariance(self):
        rows = np.array([[1.02, 0.92, 0.98], [2.4, 0.64, 0.94], [1.4, 0.41, 0.75], [1.32, 0.81, 0.96]])
        x = np.repeat(rows, 37, axis=0)
        rng = np.random.default_rng(570)
        x += rng.uniform(-0.005, 0.005, x.shape)
        labels, info = classify(x)
        self.assertEqual(labels[:37], ["近圆型"] * 37)
        self.assertEqual(labels[37:74], ["杆状型"] * 37)
        self.assertEqual(labels[74:111], ["异形型"] * 37)
        self.assertNotIn("杆状型", labels[111:])
        self.assertEqual(sum(item["count"] for item in info["clusters"]), len(labels))
        self.assertEqual(sum(info["counts"].values()), len(labels))
        shuffle = rng.permutation(len(x))
        labels2, info2 = classify(x[shuffle])
        self.assertEqual([labels[i] for i in shuffle], labels2)
        self.assertEqual(info, info2)

    def test_outlier_does_not_seed_a_rod_group(self):
        features = [[1, 0.97, 0.99]] * 500 + [[9, 0.27, 0.96]]
        labels, info = classify(features)
        self.assertEqual(labels[-1], "过渡型")
        self.assertEqual(info["counts"]["近圆型"], 500)
        self.assertEqual(info["counts"]["杆状型"], 0)
