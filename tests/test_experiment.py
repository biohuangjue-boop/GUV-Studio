"""Synthetic tests of the shared experiment format and project-local version gate."""

import json
import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.library import Library, experiment

DATA = dict(project="示例项目", experiment="演示", author="记录人", date="2024-02-29", notes="特殊备注")
TEMPLATE = dict(
    schema="guv.experiment.v1",
    timing=dict(
        start="15:03:01",
        timezone="+08:00",
        zero="开始记录",
        interval="0.250",
        unit="s",
        duration="2",
        durationUnit="min",
        note="仅为记录",
    ),
    lipids=[dict(name="L1", value="0", unit="mol%"), dict(name="L2", value="1.00", unit="质量份")],
    dna=[dict(name="编号 A", value="", unit="nM")],
    dyes=[dict(name="标记 A", channel="C01", target="膜区"), dict(channel="C02", note="未命名")],
    osmotic=[dict(side="内部", value=".5", unit="mOsm/kg", method="测试"), dict(side="外部", unit="mOsm/L")],
)


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "项目.running"
        self.project.mkdir()
        self.path = self.project / experiment.FILENAME

    def test_no_file_is_no_measurement(self):
        self.assertIsNone(experiment.load(self.project))
        self.assertEqual(list(self.project.iterdir()), [])
        with self.assertRaises(FileNotFoundError):
            experiment.load(self.root / "missing")
        self.assertIsNone(experiment.inherit(self.project, self.root))
        self.assertFalse((self.root / experiment.FILENAME).exists())

    def test_old_record_stays_byte_identical_on_read(self):
        db = Library(self.root)
        first = db.save(DATA)
        self.assertNotIn("template", first["data"])
        file = db.path / "versions" / first["version"] / "record.json"
        before = file.read_bytes()
        child = db.save(dict(DATA, template=TEMPLATE), parent=first["version"])
        self.assertEqual(db.get(first["version"]), first)
        self.assertEqual(db.get(child["version"]), child)
        self.assertEqual(file.read_bytes(), before)

    def test_template_preserves_measured_zero_missing_precision_and_units(self):
        current = experiment.save(self.project, dict(DATA, template=TEMPLATE), base=None)
        self.assertEqual(experiment.load(self.project), current)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf8")), current)
        tpl = current["data"]["template"]
        self.assertEqual(tpl["timing"], TEMPLATE["timing"])
        self.assertEqual(tpl["lipids"][0]["value"], "0")
        self.assertEqual(tpl["lipids"][1]["value"], "1.00")
        self.assertEqual(tpl["dna"][0]["value"], "")
        self.assertEqual([s["unit"] for s in tpl["osmotic"]], ["mOsm/kg", "mOsm/L"])
        self.assertEqual(tpl["dyes"][1]["name"], "")
        self.assertEqual(current["data"]["notes"], DATA["notes"])
        tpl["dna"][0]["value"] = "9"
        self.assertEqual(experiment.load(self.project)["data"]["template"]["dna"][0]["value"], "")

    def test_invalid_template_never_commits(self):
        db = Library(self.root)
        cases = [
            dict(schema="unknown"),
            dict(unsupported=True),
            dict(timing="12:00"),
            dict(lipids=[dict(name="")]),
            dict(dna=[dict(name="A", value="2")]),
            dict(dna=[dict(name="A", value=0, unit="x")]),
            dict(dna=[dict(name="A", value="1e3", unit="x")]),
            dict(dyes=[dict(target="未标记")]),
            dict(dyes=[dict(name="A", channel="C", extra="x")]),
            dict(osmotic=[dict(side=" ")]),
            dict(osmotic=[dict(side="A", value="-1", unit="x")]),
            dict(lipids=[dict(name="L")] * 501),
            dict(dna=[None]),
            dict(osmotic=None),
        ]
        for bad in [
            dict(start="8:30"),
            dict(start="24:01"),
            dict(start="00:00:60"),
            dict(timezone="+14:01"),
            dict(timezone="UTC"),
            dict(duration="NaN", durationUnit="h"),
            dict(interval="1", unit="h", duration="0"),
            dict(interval="1", unit="sec"),
        ]:
            cases.append(dict(timing=bad))
        for changes in cases:
            data = dict(DATA, template=dict(TEMPLATE, **changes))
            with self.subTest(changes=list(changes)):
                with self.assertRaises(ValueError):
                    experiment.save(self.project, data, base=None)
                with self.assertRaises(ValueError):
                    db.save(data)
        self.assertFalse(self.path.exists())
        self.assertFalse(db.list_records())

    def test_restore_derive_edit_and_relink(self):
        db = Library(self.root)
        original = db.save(dict(DATA, template=TEMPLATE))
        local = experiment.attach(self.project, original, db.library_id)
        self.assertEqual(local["data"], original["data"])
        self.assertEqual(
            local["origin"],
            dict(libraryId=db.library_id, recordId=original["recordId"], version=original["version"]),
        )
        revised = experiment.save(self.project, dict(local["data"], author="乙"), base=local["version"])
        self.assertEqual(revised["parent"], local["version"])
        self.assertEqual(revised["origin"], local["origin"])
        self.assertEqual(experiment.read_version(self.project, local["version"]), local)
        self.assertEqual(experiment.read_version(self.project, revised["version"]), revised)
        derived = self.root / "derived"
        derived.mkdir()
        self.assertEqual(experiment.inherit(self.project, derived), revised)
        self.assertEqual(experiment.inherit(self.project, derived), revised)
        self.assertEqual(experiment.load(derived), revised)
        with self.assertRaises(FileNotFoundError):
            experiment.read_version(derived, local["version"])
        second = db.save(revised["data"], parent=original["version"])
        with self.assertRaises(experiment.StaleExperiment):
            experiment.attach(self.project, second, db.library_id)
        attached = experiment.attach(self.project, second, db.library_id, base=revised["version"])
        self.assertEqual(attached["origin"]["version"], second["version"])
        self.assertEqual(attached["parent"], revised["version"])
        self.assertEqual(db.get(original["version"]), original)
        with self.assertRaises(experiment.StaleExperiment):
            experiment.inherit(self.project, derived)
        self.assertEqual(experiment.load(derived), revised)

    def test_concurrent_editors_only_one_commit_per_base(self):
        initial = experiment.save(self.project, DATA, base=None)
        barrier = Barrier(8)

        def attempt(i):
            barrier.wait(timeout=10)
            try:
                return experiment.save(self.project, dict(DATA, notes=str(i)), base=initial["version"])
            except experiment.StaleExperiment:
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            committed = [v for v in pool.map(attempt, range(8)) if v]
        self.assertEqual(committed, [experiment.load(self.project)])
        self.assertEqual(experiment.read_version(self.project, initial["version"]), initial)

    def test_failed_publish_retry_and_corruption(self):
        first = experiment.save(self.project, DATA, base=None)
        replace = Path.replace

        def fail(path, target):
            if target == self.path:
                raise OSError("模拟写入失败")
            return replace(path, target)

        with patch.object(Path, "replace", fail), self.assertRaises(OSError):
            experiment.save(self.project, dict(DATA, template=TEMPLATE), base=first["version"])
        self.assertEqual(experiment.load(self.project), first)
        self.assertFalse(list((self.project / experiment.HISTORY).glob("*.writing")))
        experiment.save(self.project, dict(DATA, template=TEMPLATE), base=first["version"])
        self.path.write_text("{}", encoding="utf8")
        with self.assertRaises(ValueError):
            experiment.save(self.project, DATA, base=None)
        self.assertEqual(self.path.read_text(), "{}")
        self.assertEqual(experiment.read_version(self.project, first["version"]), first)

    def test_invalid_references_and_hard_links(self):
        for ref in ["../../../", "0" * 33, 1, None]:
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                experiment.read_version(self.project, ref)
        with self.assertRaises(ValueError):
            experiment.save(self.project, DATA, base=None, origin=dict(path="elsewhere"))
        outside = self.root / "outside"
        outside.write_bytes(b"external")
        try:
            os.link(outside, self.path)
        except OSError as exc:
            self.skipTest(f"无法建立本地硬链接 {exc}")
        with self.assertRaises(ValueError):
            experiment.load(self.project)
        with self.assertRaises(ValueError):
            experiment.save(self.project, DATA, base=None)
        self.assertEqual(outside.read_bytes(), b"external")

    def test_history_cannot_link_outside(self):
        history = self.project / experiment.HISTORY
        outside = self.root / "elsewhere"
        outside.mkdir()
        try:
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(outside), str(history))
            else:
                os.symlink(outside, history, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"无法建立目录链接 {exc}")
        with self.assertRaises((ValueError, FileExistsError)):
            experiment.save(self.project, DATA, base=None)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
