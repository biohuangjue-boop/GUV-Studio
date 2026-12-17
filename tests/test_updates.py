"""No live network or desktop changes. Exercise the client against an actual RSA signature."""

import base64
import hashlib
import io
import json
import os
import ssl
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from guvstudio import __version__
from guvstudio import updates as u


class Stream(io.BytesIO):
    def __init__(self, data, status=200, **headers):
        super().__init__(data)
        self.status, self.headers = status, headers


class Updates(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.folder = Path(td.name) / "updates"
        self.stop = threading.Event()
        self.data = b"installer bytes"
        self.rel = u.Release("9999.0.1", len(self.data), hashlib.sha256(self.data).hexdigest(), "test")

    @unittest.skipUnless(sys.platform == "win32", "Requires Windows CNG")
    def test_real_signature_and_tampering(self):
        data = Path(__file__).with_name("update_fixture.json").read_bytes()
        with patch.object(u, "_open", return_value=Stream(data)) as server:
            self.assertEqual(u.check_latest(self.stop).version, "0.0.1")
            server.assert_called_once_with(f"{u.LATEST}/download/{u.MANIFEST}", direct=False)
        for field in ("payload", "signature"):
            modified = json.loads(data)
            raw = bytearray(base64.b64decode(modified[field]))
            raw[-4] ^= 1
            modified[field] = base64.b64encode(raw).decode()
            with self.assertRaisesRegex(u.UpdateError, "签名"):
                u.parse_manifest(json.dumps(modified).encode())

    def test_proxy_failure_requires_manual_choice_and_never_ignores_certificates(self):
        local = {"https": "http://127.0.0.1:5000"}
        with patch.object(u, "getproxies", return_value=local), patch.object(u, "build_opener") as builder:
            builder.return_value.open.side_effect = u.URLError(ssl.SSLEOFError("closed"))
            with self.assertRaises(u.LocalProxyUnavailable):
                u.check_latest(self.stop)
            self.assertEqual(builder.call_count, 1)
            self.assertEqual(len(builder.call_args.args), 1)
            builder.return_value.open.side_effect = u.URLError(ssl.SSLCertVerificationError("invalid"))
            for direct in (False, True):
                with self.assertRaisesRegex(u.UpdateError, "证书") as blocked:
                    u._open(u.LATEST, direct=direct)
                self.assertNotIsInstance(blocked.exception, u.LocalProxyUnavailable)
            self.assertEqual(builder.call_args.args[1].proxies, {})
            self.assertIsInstance(builder.call_args.args[0], u._GitHubOnly)
        with (
            patch.object(u, "getproxies", return_value={"https": "http://proxy.example.org:3000"}),
            patch.object(u, "build_opener") as builder,
        ):
            builder.return_value.open.side_effect = u.URLError(TimeoutError())
            with self.assertRaises(u.URLError):
                u._open(u.LATEST)
        with self.assertRaises(u.UpdateError):
            u._open("https://other.invalid/file", direct=True)

    def test_direct_mode_applies_to_the_entire_download_only_when_selected(self):
        with patch.object(u, "_open", return_value=Stream(self.data)) as server:
            u.download(self.rel, self.folder, self.stop, Mock(), direct=True)
            server.assert_called_once_with(self.rel.url, 0, direct=True)

    def test_schema_and_repo_are_pinned_even_with_valid_signature(self):
        good = u.manifest_payload(self.rel)
        with patch.object(u, "verify_signature", return_value=True):
            for value in [
                good.replace(b"biohuangjue-boop", b"other"),
                good.replace(b"Setup", b"Other"),
                good.replace(u.PREFIX, b"x" * len(u.PREFIX)),
                u.manifest_payload(replace(self.rel, size=True)),
                u.manifest_payload(replace(self.rel, size=2**31)),
                u.manifest_payload(replace(self.rel, sha256="00")),
                u.manifest_payload(replace(self.rel, version="../1")),
                u.manifest_payload(replace(self.rel, notes="a" * 1501)),
            ]:
                with self.assertRaises(u.UpdateError):
                    u.parse_manifest(
                        json.dumps({"payload": base64.b64encode(value).decode(), "signature": ""}).encode()
                    )
        for raw in (b"", b"x" * 40000, b"{", b"[]", b'{"signature":null}', b'{"payload":"%%"}'):
            with self.assertRaises(u.UpdateError):
                u.parse_manifest(raw)

    def test_pinned_redirects_and_versions(self):
        for url in (
            u.LATEST,
            self.rel.url,
            "https://release-assets.githubusercontent.com/github-production-release-asset/a",
        ):
            u._check_url(url)
        for url in (
            "http://github.com/" + u.REPOSITORY + "/releases/latest",
            "file:///C:/update",
            "https://github.com/other/download",
            "https://github.com@fake.invalid/releases/x",
            "https://release-assets.githubusercontent.com.example.org/test",
        ):
            with self.assertRaises(u.UpdateError):
                u._check_url(url)
        self.assertTrue(replace(self.rel, version="1.100.0").newer("1.99.99"))
        for bad in ("1.0.00", "2.1", "v1.2.3", "2.0.1-rc", "01.4.5", "1.0.0\n", True):
            with self.assertRaises(u.UpdateError):
                u.version_number(bad)
        for older in ("0.1.0", __version__):
            with self.assertRaises(u.UpdateError):
                u.download(replace(self.rel, version=older), self.folder, self.stop, Mock())
        self.assertFalse(self.folder.exists())

    def test_resume_and_restart(self):
        for partial in (True, False):
            tail = (
                Stream(
                    self.data[6:], 206, **{"Content-Range": f"bytes 6-{len(self.data) - 1}/{len(self.data)}"}
                )
                if partial
                else Stream(self.data)
            )
            with (
                patch.object(u, "_open", side_effect=[Stream(self.data[:6]), tail]) as server,
                patch.object(self.stop, "wait"),
            ):
                progress = Mock()
                path = u.download(self.rel, self.folder, self.stop, progress)
                self.assertEqual(path.read_bytes(), self.data)
                self.assertEqual(path.suffix, ".exe")
                server.assert_called_with(self.rel.url, 6, direct=False)
                progress.assert_called_with(len(self.data), len(self.data))
        self.assertFalse(list(self.folder.glob("*.part")))

    def test_network_errors_corruption_and_cancel(self):
        for stream in (
            Stream(b"*" * len(self.data)),
            Stream(self.data + b"x"),
            Stream(self.data, 206),
            Stream(self.data, **{"Content-Length": "2"}),
            ConnectionError("fail"),
        ):
            mocked = dict(side_effect=stream) if isinstance(stream, Exception) else dict(return_value=stream)
            with (
                patch.object(u, "_open", **mocked),
                patch.object(self.stop, "wait"),
                self.assertRaises(u.UpdateError),
            ):
                u.download(self.rel, self.folder, self.stop, Mock())
            self.assertFalse(list(self.folder.iterdir()))
        with patch.object(u, "_open", return_value=Stream(self.data)), self.assertRaises(u.Cancelled):
            u.download(self.rel, self.folder, self.stop, lambda *_: self.stop.set())
        self.assertFalse(list(self.folder.iterdir()))

    def test_launch_rechecks_file_and_cleanup_scoped(self):
        self.folder.mkdir()
        setup = self.folder / "GUVStudio-9999.0.1-abcd1234.exe"
        setup.write_bytes(self.data)
        keep = self.folder / "user.exe"
        keep.write_bytes(self.data)
        stale = self.folder / "GUVStudio-0.0.1-abcd1234.part"
        stale.write_bytes(self.data)
        with (
            patch.object(u, "installation", return_value=self.folder.parent),
            patch.object(u.subprocess, "Popen") as popen,
        ):
            u.cleanup_cache()
            self.assertTrue(keep.is_file() and setup.is_file() and not stale.exists())
            u.launch(setup, self.rel)
            self.assertEqual(popen.call_args.args[0], [str(setup), "--update-from", str(os.getpid())])
            setup.write_bytes(b"someone changed this")
            with self.assertRaises(u.UpdateError):
                u.launch(setup, self.rel)
            self.assertEqual(popen.call_count, 1)

    @unittest.skipUnless(sys.platform == "win32", "Windows installation")
    def test_portable_is_not_an_installation(self):
        root = self.folder.parent / "GUVStudio"
        root.mkdir()
        marker = root / ".guv-studio-install"
        with (
            patch.dict(os.environ, LOCALAPPDATA=str(root.parent)),
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(root / "app/GUV Studio.exe")),
        ):
            self.assertIsNone(u.installation())
            marker.write_text("GUVStudio " + __version__, "utf-8-sig")
            self.assertEqual(u.installation(), root)
            with patch.object(sys, "executable", str(root / "portable/GUV Studio.exe")):
                self.assertIsNone(u.installation())
