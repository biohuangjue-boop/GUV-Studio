"""Controlled identities and exact observation counts for the synthetic benchmark."""

import unittest

from tools.guvbench_scores import score


def obj(key, x=0, radius=10):
    return key, x, 0, radius


class ScoringTests(unittest.TestCase):
    def test_renumbering_and_reordering_are_irrelevant(self):
        truth = [[obj(1), obj(2, 40)]] * 3
        pred = [[obj(87, 40), obj(65)]] * 3
        result = score(truth, pred)
        self.assertEqual(result["matches"], [[(0, 1), (1, 0)]] * 3)
        self.assertEqual((result["idtp"], result["idf1"], result["consistent"]), (6, 1.0, 2))
        self.assertEqual((result["switches"], result["wrong_links"], result["links"]), (0, 0, 4))

    def test_identity_swap_is_not_a_detection_failure(self):
        truth = [[obj(1), obj(2, 40)]] * 2
        result = score(truth, [truth[0], [obj(2), obj(1, 40)]])
        self.assertEqual((result["gt"], result["detected"], result["matched"]), (4, 4, 4))
        self.assertEqual((result["idtp"], result["idfp"], result["idfn"]), (2, 2, 2))
        self.assertEqual((result["switches"], result["wrong_links"], result["links"]), (2, 2, 2))
        self.assertEqual((result["idf1"], result["consistent"]), (0.5, 0))

    def test_missing_and_pending_do_not_reset_continuity(self):
        result = score([[obj(1)]] * 5, [[obj(8)], [], [obj(-4)], [obj(9)], [obj(9), obj(8, 50)]])
        self.assertEqual((result["gt"], result["detected"], result["matched"]), (5, 5, 4))
        self.assertEqual((result["pending"], result["fp"], result["fn"]), (1, 1, 1))
        self.assertEqual((result["idtp"], result["idf1"]), (2, 0.4))
        self.assertEqual((result["switches"], result["wrong_links"], result["links"]), (1, 0, 1))
        self.assertEqual(result["consistent"], 0)

    def test_reusing_a_label_across_a_gap_contaminates_both_tracks(self):
        result = score([[obj(1)], [], [obj(2)]], [[obj(39)], [], [obj(39)]])
        self.assertEqual((result["wrong_links"], result["links"], result["switches"]), (1, 1, 0))
        self.assertEqual((result["consistent"], result["tracks"], result["idtp"]), (0, 2, 1))

    def test_cardinality_before_distance_and_identity_blind_matching(self):
        result = score([[obj(1), obj(2, 8)]], [[obj(1, 3), obj(2, -4)]])
        self.assertEqual(result["matches"], [[(0, 1), (1, 0)]])
        result = score([[obj(1), obj(2, 5)]], [[obj(1, 4), obj(2, 1)]])
        self.assertEqual(result["matches"], [[(0, 1), (1, 0)]])

    def test_global_assignment_beats_local_majority(self):
        # Truth 1 mostly uses ID 9, but assigning 9 to truth 2 gives six correct matches.
        truth = [[obj(1)]] * 7 + [[obj(2)]] * 3
        pred = [[obj(9)]] * 4 + [[obj(8)]] * 3 + [[obj(9)]] * 3
        self.assertEqual(score(truth, pred)["idtp"], 6)

    def test_gates_are_inclusive_and_no_data_has_no_credit(self):
        truth = [[obj(1)]] * 5
        pred = [[obj(9, 6, 5)], [obj(9, 6, 20)], [obj(9, 6.01)], [obj(9, 0, 4.99)], [obj(9, 0, 21)]]
        self.assertEqual(score(truth, pred)["matches"], [[(0, 0)], [(0, 0)], [], [], []])
        self.assertEqual(score([[]], [[]])["idf1"], 0)
        self.assertEqual(score([[obj(1)]], [[obj(-3)]])["idtp"], 0)
        with self.assertRaises(ValueError):
            score([[]], [])
        with self.assertRaises(ValueError):
            score([[obj(1)]], [[obj(2), obj(2)]])
