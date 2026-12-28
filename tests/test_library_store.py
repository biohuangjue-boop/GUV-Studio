"""Exercise an isolated shared-folder library without a NAS or experimental data."""

import hashlib
import json
import os
import shutil
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.library import Library, store

DATA = dict(project="样例项目", experiment="通道成像", author="记录员甲")


class LibraryStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_full_fidelity_roundtrip_and_versioned_snapshots(self):
        db = Library(self.root)
        self.assertEqual(db.path, self.root / "GUV-Library")
        self.assertEqual(db.list_records(), [])
        details = dict(
            DATA,
            date="2024-02-29",
            sample="A02",
            batch="B",
            replicate="01",
            members=["记录员甲", "记录员乙"],
            instrument="显微镜 F",
            condition="对照组",
            protocol="第 1 步\n第 2 步",
            notes="备注 🧪",
            findings="观察",
            conclusion="结论未定",
            conditions=[dict(category="温度", name="实测", value="0", unit="°C", note="多行\n备注")],
            outcomes=[dict(category="计数", name="入组数", value="0", unit="颗", note="未入选")],
        )
        result = dict(values=[None, 0, 1.005], label="一项归档摘要")
        first = db.save(details, result=result)
        self.assertEqual(details, first["data"])
        self.assertEqual(result, first["result"])
        self.assertIsNone(first["parent"])
        self.assertIsNotNone(datetime.fromisoformat(first["savedAt"]).tzinfo)
        result["values"].append(5)
        details["members"].clear()
        reader = Library(db.path)
        self.assertEqual(reader.library_id, db.library_id)
        self.assertEqual(reader.get(first["version"]), first)
        second = reader.save(dict(DATA, project="重命名", author="记录员乙"), parent=first["version"])
        self.assertEqual(second["recordId"], first["recordId"])
        self.assertEqual(second["parent"], first["version"])
        self.assertIsNone(second["result"])
        self.assertNotEqual(second["version"], first["version"])
        self.assertEqual({r["version"] for r in db.list_records()}, {first["version"], second["version"]})
        self.assertEqual(db.get(first["version"]), first)

    def test_numeric_channel_ids_have_stable_checksum(self):
        db = Library(self.root)
        record = db.save(DATA, result={"channels": {2: "B", 10: "J"}})
        self.assertEqual(record["result"]["channels"], {"2": "B", "10": "J"})
        self.assertEqual(db.get(record["version"]), record)

    def test_unknown_missing_invalid_fields_and_limits(self):
        db = Library(self.root)
        cases = [
            dict(extra="unknown"),
            dict(author=" "),
            dict(project=""),
            dict(experiment=None),
            dict(date="2026-02-29"),
            dict(date="20260101"),
            dict(members="甲"),
            dict(members=[""]),
            dict(members=["a"] * 251),
            dict(notes="a" * 100001),
            dict(protocol="\0"),
            dict(conditions=[{"unit": "x"}]),
            dict(conditions=[{"name": "x", "unknown": False}]),
            dict(outcomes=[{"name": "x", "value": 0}]),
            dict(outcomes=[{"name": "x"}] * 501),
            dict(conditions=[{"name": "x", "value": "测" * 5000}] * 300),
        ]
        for changes in cases:
            with self.subTest(keys=list(changes)), self.assertRaises(ValueError):
                db.save(dict(DATA, **changes))
        for bad in ([], "text", dict(x=float("nan")), dict(x="a" * (4 * 1024**2))):
            with self.assertRaises(ValueError):
                db.save(DATA, result=bad)
        self.assertEqual(db.list_records(), [])
        row = db.save(dict(DATA, outcomes=[dict(name="数据", value="0")]))
        self.assertEqual(row["data"]["outcomes"][0]["value"], "0")
        self.assertEqual(row["data"]["outcomes"][0]["note"], "")

    def test_branched_concurrent_saves_and_simultaneous_initialization(self):
        n = 8
        barrier = threading.Barrier(n)

        def connect(_):
            barrier.wait(timeout=10)
            return Library(self.root)

        with ThreadPoolExecutor(max_workers=n) as pool:
            clients = list(pool.map(connect, range(n)))
            self.assertEqual(len({client.library_id for client in clients}), 1)
            parent = clients[0].save(DATA)

            def child(i):
                barrier.wait(timeout=10)
                return clients[i].save(dict(DATA, author=f"成员{i}"), parent=parent["version"])

            children = list(pool.map(child, range(n)))
        records = clients[0].list_records()
        self.assertEqual(len(records), n + 1)
        self.assertEqual({r["recordId"] for r in records}, {parent["recordId"]})
        self.assertEqual({r["parent"] for r in children}, {parent["version"]})
        self.assertEqual(len({r["version"] for r in records}), n + 1)
        self.assertEqual(clients[0].warnings, [])

    def test_invalid_and_missing_parents_never_write(self):
        db = Library(self.root)
        for version in ("../records", "", "a" * 32, 12, "1" * 32 + "\\file", [], "x" * 32):
            with self.subTest(version=version), self.assertRaises(ValueError):
                db.save(DATA, parent=version)
        self.assertEqual(db.list_records(), [])

    def test_incomplete_directory_and_failed_and_collision_writes(self):
        db = Library(self.root)
        row = db.save(DATA)
        versions = db.path / "versions"
        stopped = versions / "GUV-paused.running"
        stopped.mkdir()
        (stopped / "record.json").write_text("partial")
        with patch.object(store.os, "fsync", side_effect=OSError("模拟断网")), self.assertRaises(OSError):
            db.save(DATA)
        with (
            patch.object(store, "uuid4", return_value=UUID(row["version"])),
            self.assertRaises(FileExistsError),
        ):
            db.save(dict(DATA, notes="不要写入"))
        self.assertEqual(db.list_records(), [row])
        self.assertTrue(stopped.is_dir())
        self.assertEqual(db.warnings, [])

    def test_corrupt_record_does_not_hide_unrelated_records(self):
        db = Library(self.root)
        r = db.save(DATA)
        db.save(DATA, parent=r["version"])
        third = db.save(DATA)
        bad = db.path / "versions" / r["version"] / "record.json"
        bad.write_bytes(bad.read_bytes().replace("记录员甲".encode(), "记录员乙".encode()))
        self.assertEqual(db.list_records(), [third])
        self.assertEqual(len(db.warnings), 2)
        with self.assertRaises(ValueError):
            db.get(r["version"])

    def test_version_cannot_join_an_unrelated_chain_or_form_a_cycle(self):
        db = Library(self.root)
        first = db.save(DATA)
        second = db.save(DATA)
        revision = db.save(DATA, parent=first["version"])
        path = db.path / "versions" / revision["version"] / "record.json"
        envelope = json.loads(path.read_bytes())
        for parent in (second["version"], revision["version"]):
            envelope["record"]["parent"] = parent
            envelope["sha256"] = hashlib.sha256(store._encode(envelope["record"])).hexdigest()
            path.write_bytes(store._encode(envelope))
            self.assertEqual({r["version"] for r in db.list_records()}, {first["version"], second["version"]})
            with self.assertRaises(ValueError):
                db.get(revision["version"])

    def test_missing_foreign_and_replaced_root(self):
        with self.assertRaises(OSError):
            Library(self.root / "not-mounted")
        with self.assertRaises(ValueError):
            Library("")
        db = Library(self.root)
        first = db.save(DATA)
        backup = self.root / "elsewhere"
        db.path.rename(backup)
        with self.assertRaises(OSError):
            db.save(DATA)
        self.assertFalse(db.path.exists())
        other = Library(self.root)
        with self.assertRaises(ValueError):
            db.save(DATA)
        shutil.copytree(backup / "versions" / first["version"], other.path / "versions" / first["version"])
        self.assertEqual(other.list_records(), [])
        self.assertEqual(len(other.warnings), 1)
        (other.path / "library.json").write_text("{}")
        with self.assertRaises(ValueError):
            Library(self.root)

    def test_dont_adopt_a_foreign_directory(self):
        folder = self.root / "GUV-Library"
        folder.mkdir()
        (folder / "keep.txt").write_text("external")
        with self.assertRaises(ValueError):
            Library(self.root)
        self.assertEqual([p.name for p in folder.iterdir()], ["keep.txt"])

    def test_linked_version_excluded(self):
        db = Library(self.root)
        row = db.save(DATA)
        target = db.path / "versions" / row["version"]
        external = self.root / "external"
        target.rename(external)
        try:
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(external), str(target))
            else:
                os.symlink(external, target, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"此系统无法创建测试目录符号链接 · {exc}")
        self.assertEqual(db.list_records(), [])
        self.assertEqual(len(db.warnings), 1)
        with self.assertRaises(ValueError):
            db.get(row["version"])


if __name__ == "__main__":
    unittest.main()
