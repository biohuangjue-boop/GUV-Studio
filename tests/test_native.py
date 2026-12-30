import json
import unittest
from unittest.mock import patch

from guvstudio.records import intake, native, submission


class NativeTests(unittest.TestCase):
    def test_multiple_same_kind_and_zero(self):
        d = native.blank()
        d["ingredients"] = {str(i): dict(name=str(i), kind="component") for i in range(20)}
        rows = [dict(ingredient=k, n=int(k), unit="µL") for k in d["ingredients"]]
        d["work_process"]["dispensing"]["tubes"].append(dict(name="sample", inputs=rows))
        native.check(d)
        self.assertEqual(native.migrate(json.loads(submission.encode(d))), d)
        rows.append(dict(ingredient="bad", n=0, unit="µL"))
        with self.assertRaises(ValueError):
            native.check(d)

    def test_migration(self):
        doc = native.blank()
        doc["ingredients"]["x"] = dict(name="test", kind="component", volume_ul=2)
        dose = dict(ingredient="x", n=2, unit="µL")
        doc["recorded_amounts"] = [dose]
        doc["work_process"]["mix"]["inputs"].append(dose)
        migrated = native.migrate(doc)
        self.assertEqual(sum(len(b["inputs"]) for b in native.batches(migrated)), 1)
        self.assertNotIn("recorded_amounts", migrated)
        self.assertNotIn("volume_ul", migrated["ingredients"]["x"])

    def test_fresh_and_reviewed(self):
        with patch.object(submission, "source_pdf", return_value={"sha256":"abc"}), patch.object(
                intake, "request", side_effect=[native.blank() for _ in range(4)]) as request:
            first = intake.extract(None, "synthetic")
            first["meta"]["title"] = "edited"
            again = intake.extract(None, "synthetic")
            self.assertEqual(request.call_count, 4)
            self.assertIsNone(again["meta"]["title"])

    def test_missing_batch(self):
        d = native.blank()
        d["work_process"]["mix"]["source"] = "a 1 µL + b 1 µL"
        d["ingredients"]["a"] = dict(name="a", kind="component")
        d["work_process"]["mix"]["inputs"] = [dict(ingredient="a", n=1, unit="µL")]
        self.assertTrue(intake.batch_issues(d))
