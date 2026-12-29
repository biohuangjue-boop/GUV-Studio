"""Package boundaries and recovery contracts across the source and frozen layouts."""

import ast
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import analysis
import package_setup
from guvstudio import __version__, api
from guvstudio.project.templates import TEMPLATES, VIEWER


class Architecture(unittest.TestCase):
    def test_core_and_batch_do_not_depend_on_gui_or_legacy_wrappers(self):
        def imports(source):
            for node in ast.walk(ast.parse(source.read_text("utf-8-sig"))):
                if isinstance(node, ast.ImportFrom):
                    yield node.module or ""
                    if node.module == "guvstudio":
                        yield from ("guvstudio." + name.name for name in node.names)
                elif isinstance(node, ast.Import):
                    yield from (name.name for name in node.names)

        for p in (ROOT / "guvstudio").rglob("*.py"):
            if p.parent.name == "desktop" or p.stem == "cli":
                continue
            for dep in imports(p):
                self.assertNotIn(dep.split(".")[0], {"app", "analysis", "tkinter"}, str(p))
                self.assertFalse(dep.startswith("guvstudio.desktop"), str(p))

    def test_public_exports_share_the_implementation(self):
        self.assertEqual(package_setup.release_version(), __version__)
        self.assertIn("GUV Studio " + __version__, package_setup.manual(__version__))
        for name in ("Source", "Options", "Cancelled", "run", "run_smart", "run_full_project"):
            self.assertIs(getattr(api, name), getattr(analysis, name))
        self.assertTrue(set(api.__all__).issubset(vars(api)))
        self.assertNotIn("from analysis", (ROOT / "guvstudio/api.py").read_text("utf8"))

    def test_offline_viewer_and_server_use_the_same_dependencies(self):
        self.assertIn("参数与追踪复核.html", TEMPLATES)
        for dest, asset in TEMPLATES.items():
            self.assertTrue((VIEWER / asset).is_file(), dest)
            if dest not in {"单球原图与轨迹.html", "GUV预览.html", "入选复核.html", "参数与追踪复核.html",
                            "筛选后导出.html", "数据简表.html"}:
                continue
            html = (VIEWER / asset).read_text("utf-8-sig")
            if "reliable_tracks.js" in html:
                self.assertLess(html.index("ranking_rule.js"), html.index("reliable_tracks.js"), dest)
            for ref in re.findall(r'<(?:script|link)[^>]*?(?:href|src)="([^"]+)"', html):
                if ref.startswith("data/"):
                    continue
                self.assertIn(ref, TEMPLATES, dest)

    def test_release_failure_restores_old_files(self):
        with tempfile.TemporaryDirectory() as f:
            root = Path(f)
            old = root / "out"
            old.mkdir()
            (old / "alias.exe").write_bytes(b"old alias")
            (old / "guide.txt").write_bytes(b"old guide")
            items = {name: root / name for name in ("archive.zip", "alias.exe", "guide.txt")}
            for f in items.values():
                f.write_bytes(b"new")
            replace = os.replace

            def fail(src, dst):
                if Path(src) == items["guide.txt"]:
                    raise PermissionError("busy")
                return replace(src, dst)

            with patch("os.replace", side_effect=fail):
                self.assertRaises(PermissionError, package_setup._publish_all, items, old)
            self.assertEqual((old / "alias.exe").read_bytes(), b"old alias")
            self.assertEqual((old / "guide.txt").read_bytes(), b"old guide")
            self.assertFalse((old / "archive.zip").exists())
            self.assertFalse(list(root.glob("*.previous")))


if __name__ == "__main__":
    unittest.main()
