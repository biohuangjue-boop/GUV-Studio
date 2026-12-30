import json
import tempfile
import unittest
from pathlib import Path

from guvstudio.records import convert, schema, workflow


class WorkflowTest(unittest.TestCase):
    def test_roundtrip(self):
        doc = schema.new_document()
        inner = doc["record"]["inner_phase"]
        inner.update(mix_note="Mix 5 tubes: A (2 ul) + B (3 μL)",
                     lipids=[{"name": "L", "volume_ul": 0}],
                     scaffolds=[{"name": "D", "volume_ul": None}],
                     proteins=[{"name": "P", "volume_ul": 8}])
        doc["record"]["groups"] = [dict(name="one", scaffold_name="D", scaffold_ul=1,
                                         protein_name="p", protein_ul=0, mix_ul=2, water_ul=0)]
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "draft.json"
            convert.save(doc, file)
            result = json.loads(file.read_bytes())
        self.assertEqual(result["schema_version"], 2)
        process = result["work_process"]
        self.assertEqual(process["lipid_preparation"]["mode"], "shared")
        self.assertEqual(process["mix"]["tubes"], 5)
        self.assertEqual([i["n"] for i in process["mix"]["inputs"]], [2, 3])
        items = process["dispensing"]["tubes"][0]["inputs"]
        self.assertEqual([i["n"] for i in items], [2, 1, 0, 0])
        self.assertEqual(items[1]["ingredient"], result["recorded_amounts"][0]["ingredient"])
        self.assertEqual(workflow.pack(workflow.unpack(result)), result)
        items[1]["unit"] = "invalid"
        with self.assertRaises(ValueError):
            workflow.unpack(result)
        items[1].update(unit="µL", ingredient="unknown")
        with self.assertRaises(ValueError):
            workflow.unpack(result)

    def test_legacy_and_manual(self):
        doc = schema.new_document()
        inner = doc["record"]["inner_phase"]
        inner["lipids"] = [{"name": "L", "layer": "outer"}]
        inner["mix_note"] = "Mix: a(1 ul) + unknown"
        self.assertIs(workflow.unpack(doc), doc)
        p = workflow.pack(doc)["work_process"]
        self.assertEqual(p["lipid_preparation"]["mode"], "separate")
        self.assertFalse(p["mix"]["inputs"])
        inner["mix_note"] = "Mix: a(1 ul)"
        doc.setdefault("sources", {})["inner_phase.mix_components"] = {"from": "manual"}
        self.assertFalse(workflow.pack(doc)["work_process"]["mix"]["inputs"])
