import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from guvstudio.records import autonomous, client, convert, document, schema


class RecordSDKTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "example.pdf"
        self.path.write_bytes(b"example")
        self.pages = [dict(page=1, readable=True, lines=[(2, "Intro")], tables=[
            dict(id="P1T1", bbox=(0, 5, 20, 20), rows=[["a", "b", "c"], ["one", None, "two"]])
        ])]

    def extract(self, values, **options):
        config = dict(dialect="anthropic", api_key="offline")
        with patch.object(client, "endpoints", return_value=[config]), \
                patch.object(autonomous, "_agent", return_value={"values": values}):
            return autonomous.extract(self.path, pages=self.pages, **options)

    def test_table_separation(self):
        self.assertIn("| one |  | two |", document.markdown(self.pages))
        index = document.markdown(self.pages, index=True)
        self.assertIn("P1T1", index)
        self.assertNotIn("two", index)

    def test_manual_and_mixed_pages(self):
        self.pages.append(dict(page=2, readable=False, lines=[], tables=[]))
        doc = schema.new_document()
        doc["origin"]["sha256"] = hashlib.sha256(b"example").hexdigest()
        convert.apply_manual(doc, {"meta.title": "Kept"})
        result = self.extract({"meta.title": "Other", "groups": [{"name": "Y"}]}, into=doc)
        self.assertEqual(result["record"]["meta"]["title"], "Kept")
        self.assertEqual(result["record"]["groups"][0]["name"], "Y")
        self.assertIn("第 2 页", str(result["warnings"]))

    def test_duplicate_is_flagged_not_dropped(self):
        doc = self.extract({"inner_phase.lipids": [{"name": "Z", "note": "alpha"},
                                                   {"name": "Z", "note": "beta"}]})
        self.assertEqual(len(doc["record"]["inner_phase"]["lipids"]), 2)
        self.assertTrue(doc["ambiguities"])

    def test_invalid_scalar_and_unreadable(self):
        with self.assertRaises(client.ApiError):
            self.extract({"groups": [{"name": ["A","B"]}]})
        self.pages[0]["readable"] = False
        with self.assertRaises(client.ApiError):
            self.extract({"meta.title": "Never"})

    def test_wrong_source(self):
        with self.assertRaises(ValueError):
            self.extract({"meta.title": "Never"}, into={"origin": {"sha256": "wrong"}})
