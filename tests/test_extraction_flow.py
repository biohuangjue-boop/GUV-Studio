"""Independent layouts and known field values. No credentials or network required."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from guvstudio.records import client, convert
from guvstudio.records.tables import reconcile


class ExtractionFlow(unittest.TestCase):
    def extract(self, text, values, section):
        with patch.object(client, "send", return_value=json.dumps({"values": values})) as api:
            result = convert.convert_pdf("unseen.pdf", text=text, only=[section])
            self.assertEqual(api.call_count, 1)
            return result

    def test_cross_section_fields_and_unit_placement(self):
        cases = [
            ("成像", "通道名称 | 曝光时间(ms)\nBlue | 37\nGreen | 59",
             "imaging.channels", "name", "exposure_ms", {"Blue": 37, "Green": 59}),
            ("成像", "时间(min)\t时间点\n0\tBaseline\n15\tLater",
             "imaging.timepoints", "label", "minutes", {"Baseline": 0, "Later": 15}),
            ("分组", "Group Water\nControl 2uL\nOther 0.8µL",
             "groups", "name", "water_ul", {"Control": 2, "Other": .8}),
            ("支架", "mass(ng) Scaffold\n2.1 S17\n0.4 S24",
             "inner_phase.scaffolds", "name", "mass_ng", {"S17": 2.1, "S24": .4}),
            ("脂质", "体积(µL) 脂质\n6 Z\n13 Y",
             "inner_phase.lipids", "name", "volume_ul", {"Z": 6, "Y": 13}),
        ]
        for section, body, prefix, identity, key, expected in cases:
            with self.subTest(prefix=prefix):
                doc = self.extract(body, {prefix: [{identity: name} for name in reversed(expected)]}, section)
                rows = convert._dig(doc["record"], prefix)
                self.assertEqual({row[identity]: row[key] for row in rows}, expected)
                for i in range(len(rows)):
                    self.assertIn(doc["sources"][f"{prefix}[{i}].{key}"]["quote"].splitlines()[-1], body)

    def test_indexed_values_and_transposed_measurements(self):
        doc = self.extract("曝光时间 red green\nrun AVOID\n", {
            "imaging.channels[1].name": "green", "imaging.channels[0].name": "red",
            "imaging.channels[1].exposure_ms": 30,
        }, "成像")
        reconcile(doc, "曝光时间 green red\nrun 30ms 12ms")
        self.assertEqual([r["exposure_ms"] for r in doc["record"]["imaging"]["channels"]], [12, 30])

    def test_ambiguous_units_conflict_and_scope(self):
        for text in ("Channel Exposure\nR 4", "Channel Exposure(ms)\nR 4s",
                     "Channel Exposure(ms)\nR 3\nR 5", "Channel Exposure(ms)\fR 6"):
            doc = self.extract(text, {"imaging.channels": [{"name": "R"}]}, "成像")
            self.assertIsNone(doc["record"]["imaging"]["channels"][0]["exposure_ms"])
        doc = self.extract("Group Water\nA 2uL", {"imaging.size_unit": "px"}, "成像")
        self.assertEqual(doc["record"]["groups"], [])

    def test_manual_value_wins(self):
        doc = self.extract("Group Water\nA 3uL", {"groups": [{"name":"A"}]}, "分组")
        convert.apply_manual(doc, {"groups[0].water_ul": "8"})
        reconcile(doc, "Group Water\nA 3uL")
        self.assertEqual(doc["record"]["groups"][0]["water_ul"], 8)
        self.assertEqual(doc["sources"]["groups[0].water_ul"]["from"], "manual")
        self.assertTrue(doc["warnings"])
