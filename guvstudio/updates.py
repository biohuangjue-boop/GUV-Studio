"""Opt-in public GitHub Releases client. No Git, GitHub token or project path needed."""

import base64
import binascii
import ctypes
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies

from guvstudio import __version__

REPOSITORY = "biohuangjue-boop/GUV-Studio-Releases"
HOME = "https://github.com/" + REPOSITORY
LATEST = HOME + "/releases/latest"
FEEDBACK = HOME + "/issues/new/choose"
SETUP = "GUVStudio-Setup-x64.exe"
MANIFEST = "GUVStudio-Update.json"
PREFIX = b"GUVStudio-Update-v1\n"
# BCRYPT_RSAPUBLIC_BLOB. The non-exportable signing key stays with the publisher.
PUBLIC_KEY = (
    "UlNBMQAMAAADAAAAgAEAAAAAAAAAAAAAAQAByJY0zoUwq+Rt71pKcB2O/TWWOb7HYvWq4gMUKxnqxwt831nr"
    "WJfyBjfFRFrwman4sIFB5u7hnKEUGemb/7475oI8jG65Mvrt1/iPSGq3a4xip5Y4PxCH6+6ulecqu3tlbRUw"
    "nULQUk+aYjEv6T2ELz3tCqlYzRqrnlK9tSI6vYUB71gGCKmZh45HYb8HWSwADi/3XY0Z0heYoR7NJ48ZfWit"
    "QaIm5raTvwJ7ANKutgEUB0Vmx6PtenqsB80L6535/oYGvnvDPV3rwW58R6dbQ/msohc7pHS+D9IT/dU5Ji6y"
    "r6GERuYbMwUCI6b/GqbZtgip3YHB3sD0XLmXwrdNW2grjH1j075AXD1pB/rqerZgEFXY3BQwaj6nx1wqBiQZ"
    "9yIPf3SzqWSs9wx0LGauu6sM7J851lQDj9n+8VIo9xewI8hxZcOar1xFGSIMq6BSyOzU2xlPWTTj8dWTGAPI"
    "t7zrP+7yGJpwUD5HH4lDMjW758IDa8ZuL9M2k1y6Xp+N"
)
MAX_MANIFEST = 32 * 1024
NETWORK = (OSError, HTTPException, TimeoutError)


class UpdateError(Exception):
    """A concise, safe message without URLs with temporary signatures or system paths."""


class LocalProxyUnavailable(UpdateError):
    """A local proxy failed during connection. Changing routes requires an explicit click."""


class Cancelled(UpdateError):
    pass


def version_number(version):
    if not isinstance(version, str) or not re.fullmatch(
        r"(?:0|[1-9]\d{0,3})(?:\.(?:0|[1-9]\d{0,3})){2}", version, re.ASCII
    ):
        raise UpdateError("更新版本号无效。")
    return tuple(map(int, version.split(".")))


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    sha256: str
    notes: str

    def newer(self, current=__version__):
        return version_number(self.version) > version_number(current)

    @property
    def url(self):
        return f"{HOME}/releases/download/v{self.version}/{SETUP}"


def verify_signature(payload, signature):
    """Verify SHA256 + RSA-3072 PKCS#1 v1.5 using Windows CNG (bcrypt.dll)."""
    if sys.platform != "win32" or len(signature) != 384:
        return False
    dll = ctypes.WinDLL("bcrypt.dll", winmode=0x800)
    ptr = ctypes.c_void_p
    u32 = ctypes.c_uint32
    wide = ctypes.c_wchar_p
    dll.BCryptOpenAlgorithmProvider.argtypes = [ctypes.POINTER(ptr), wide, wide, u32]
    dll.BCryptImportKeyPair.argtypes = [ptr, ptr, wide, ctypes.POINTER(ptr), ptr, u32, u32]
    dll.BCryptVerifySignature.argtypes = [ptr, ptr, ptr, u32, ptr, u32, u32]
    dll.BCryptDestroyKey.argtypes = [ptr]
    dll.BCryptCloseAlgorithmProvider.argtypes = [ptr, u32]
    algorithm, key = ptr(), ptr()
    if dll.BCryptOpenAlgorithmProvider(ctypes.byref(algorithm), "RSA", None, 0):
        return False
    try:
        blob = base64.b64decode(PUBLIC_KEY, validate=True)
        if dll.BCryptImportKeyPair(algorithm, None, "RSAPUBLICBLOB", ctypes.byref(key), blob, len(blob), 0):
            return False
        try:
            digest = hashlib.sha256(payload).digest()
            padding_info = wide("SHA256")
            return (
                dll.BCryptVerifySignature(
                    key, ctypes.byref(padding_info), digest, len(digest), signature, len(signature), 2
                )
                == 0
            )
        finally:
            dll.BCryptDestroyKey(key)
    finally:
        dll.BCryptCloseAlgorithmProvider(algorithm, 0)


def manifest_payload(release):
    body = dict(
        repo=REPOSITORY,
        file=SETUP,
        version=release.version,
        size=release.size,
        sha256=release.sha256,
        notes=release.notes,
    )
    return PREFIX + json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def parse_manifest(raw):
    invalid = "更新清单无效，已停止更新。"
    if not raw or len(raw) > MAX_MANIFEST:
        raise UpdateError(invalid)
    try:
        envelope = json.loads(raw.decode("utf-8"))
        payload = base64.b64decode(envelope["payload"], validate=True)
        signature = base64.b64decode(envelope["signature"], validate=True)
        if not verify_signature(payload, signature):
            raise UpdateError("发行签名校验失败，已停止更新。")
        body = json.loads(payload[len(PREFIX) :].decode("utf-8"))
        result = Release(body["version"], body["size"], body["sha256"], body["notes"])
        version_number(result.version)
        if (
            payload != manifest_payload(result)
            or type(result.size) is not int
            or not (0 < result.size < 2**31)
            or not re.fullmatch("[a-f0-9]{64}", result.sha256)
            or not isinstance(result.notes, str)
            or len(result.notes) > 1500
        ):
            raise UpdateError(invalid)
        return result
    except (KeyError, TypeError, ValueError, binascii.Error, RecursionError, OSError) as exc:
        raise UpdateError(invalid) from exc


def _check_url(url):
    target = urlsplit(url)
    if target.scheme != "https" or not (
        (target.netloc == "github.com" and target.path.startswith(f"/{REPOSITORY}/releases/"))
        or target.netloc in {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
    ):
        raise UpdateError("更新下载地址异常，已停止更新。")


class _GitHubOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _local_proxy():
    proxy = getproxies().get("https") or ""
    try:
        return urlsplit(proxy if "://" in proxy else "//" + proxy).hostname in {
            "127.0.0.1",
            "localhost",
            "::1",
        }
    except ValueError:
        return False


def _open(url, offset=0, *, direct=False):
    _check_url(url)
    headers = {"User-Agent": "GUV-Studio-Updater", "Accept-Encoding": "identity", "Cache-Control": "no-cache"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    handlers = [_GitHubOnly()]
    if direct:
        handlers.append(ProxyHandler({}))
    try:
        return build_opener(*handlers).open(Request(url, headers=headers), timeout=25)
    except HTTPError:
        raise
    except (URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, ssl.SSLCertVerificationError):
            raise UpdateError("无法验证 GitHub 的 HTTPS 证书。请检查系统时间和网络设置。") from exc
        if (
            not direct
            and isinstance(reason, (ssl.SSLEOFError, TimeoutError, ConnectionError))
            and _local_proxy()
        ):
            raise LocalProxyUnavailable(
                "本机代理未能连接 GitHub。如网络允许，可选择仅本次更新直连 GitHub。不会更改系统设置。"
            ) from exc
        raise


def _stop(cancel):
    if cancel.is_set():
        raise Cancelled("已取消更新。")


def _retry(exc, attempt, cancel):
    _stop(cancel)
    if attempt >= 2 or (isinstance(exc, HTTPError) and exc.code in (403, 404)):
        raise UpdateError("暂时无法从 GitHub 获取更新。请检查网络后重试，或打开版本页。") from exc
    cancel.wait(1 + attempt)
    _stop(cancel)


def check_latest(cancel, *, direct=False):
    for attempt in range(3):
        _stop(cancel)
        try:
            with _open(f"{LATEST}/download/{MANIFEST}", direct=direct) as response:
                raw = response.read(MAX_MANIFEST + 1)
            _stop(cancel)
            return parse_manifest(raw)
        except NETWORK as exc:
            _retry(exc, attempt, cancel)


def _stream(release, handle, cancel, progress, *, direct=False):
    for attempt in range(3):
        _stop(cancel)
        try:
            start = handle.tell()
            with _open(release.url, start, direct=direct) as response:
                if response.status == 200:
                    handle.seek(0)
                    handle.truncate()
                    start = 0
                elif (
                    response.status != 206
                    or response.headers.get("Content-Range")
                    != f"bytes {start}-{release.size - 1}/{release.size}"
                ):
                    raise UpdateError("下载范围异常，已停止更新。")
                length = response.headers.get("Content-Length")
                if length is not None and length != str(release.size - start):
                    raise UpdateError("安装包大小与发行清单不一致。")
                while True:
                    _stop(cancel)
                    data = response.read(256 * 1024)
                    if not data:
                        break
                    if handle.tell() + len(data) > release.size:
                        raise UpdateError("安装包超过预期大小。")
                    handle.write(data)
                    progress(handle.tell(), release.size)
                if handle.tell() == release.size:
                    return
                raise ConnectionError("partial download")
        except NETWORK as exc:
            _retry(exc, attempt, cancel)


def verify_file(path, release):
    with path.open("rb") as src:
        if (
            os.fstat(src.fileno()).st_size != release.size
            or hashlib.file_digest(src, "sha256").hexdigest() != release.sha256
        ):
            raise UpdateError("安装包校验失败，已停止更新。")


def download(release, directory, cancel, progress, *, direct=False):
    if not release.newer():
        raise UpdateError("已阻止安装相同或更旧的版本。")
    _stop(cancel)
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=f"GUVStudio-{release.version}-", suffix=".part", dir=directory, delete=False
    ) as handle:
        temp = Path(handle.name)
        try:
            _stream(release, handle, cancel, progress, direct=direct)
            handle.close()
            _stop(cancel)
            verify_file(temp, release)
            _stop(cancel)
            dest = temp.with_suffix(".exe")
            temp.rename(dest)
            return dest
        finally:
            handle.close()
            temp.unlink(missing_ok=True)


def installation():
    if not getattr(sys, "frozen", False) or sys.platform != "win32":
        return None
    root = Path(os.environ["LOCALAPPDATA"]) / "GUVStudio"
    if Path(sys.executable).resolve() != (root / "app" / "GUV Studio.exe").resolve():
        return None
    try:
        if (root / ".guv-studio-install").read_text("utf-8-sig").strip() == f"GUVStudio {__version__}":
            return root
    except (OSError, UnicodeError):
        pass
    return None


def cleanup_cache():
    """Remove only our stale downloads; never traverse project or portable directories."""
    root = installation()
    if not root:
        return
    directory = root / "updates"
    try:
        if not directory.is_dir() or directory.is_symlink() or directory.is_junction():
            return
        for file in directory.iterdir():
            match = re.fullmatch(r"GUVStudio-(\d+\.\d+\.\d+)-[a-z0-9_]{8}\.(exe|part)", file.name)
            if (
                match
                and file.is_file()
                and not file.is_symlink()
                and (
                    version_number(match[1]) <= version_number(__version__)
                    or time.time() - file.stat().st_mtime > 7 * 86400
                )
            ):
                file.unlink(missing_ok=True)
    except (OSError, UpdateError):
        pass


@contextmanager
def _lock_installer(path):
    """Deny writes/deletion across final verification and CreateProcess on Windows."""
    if sys.platform != "win32":
        yield
        return
    dll = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    ptr = ctypes.c_void_p
    u32 = ctypes.c_uint32
    dll.CreateFileW.argtypes = [ctypes.c_wchar_p, u32, u32, ptr, u32, u32, ptr]
    dll.CreateFileW.restype = ptr
    dll.CloseHandle.argtypes = [ptr]
    handle = dll.CreateFileW(str(path), 0x80000000, 1, None, 3, 0, None)
    if handle == ptr(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        dll.CloseHandle(handle)


def launch(path, release):
    root = installation()
    if (
        root is None
        or not release.newer()
        or path.parent != root / "updates"
        or path.suffix != ".exe"
        or path.is_symlink()
        or path.resolve().parent != (root.resolve() / "updates")
    ):
        raise UpdateError("请在版本页下载 Windows 安装包。")
    with _lock_installer(path):
        verify_file(path, release)
        # A standalone .NET installer must not inherit the frozen interpreter's DLL path.
        runtime = getattr(sys, "_MEIPASS", None)
        if runtime:
            set_directory = ctypes.WinDLL("kernel32.dll", winmode=0x800).SetDllDirectoryW
            set_directory.argtypes = [ctypes.c_wchar_p]
            if not set_directory(None):
                raise UpdateError("未能初始化独立安装环境。")
        try:
            subprocess.Popen(
                [str(path), "--update-from", str(os.getpid())],
                cwd=str(path.parent),
                close_fds=True,
                env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
            )
        finally:
            if runtime:
                set_directory(runtime)
