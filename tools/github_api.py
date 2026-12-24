"""Small GitHub client for maintainers. No credentials in URLs, arguments, errors or files."""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path
from urllib.parse import quote

OWNER = "biohuangjue-boop"
PUBLIC = f"{OWNER}/GUV-Studio-Releases"
PROJECT = f"{OWNER}/GUV-Studio"
BASE = f"/repos/{PUBLIC}"
PUBLIC_ID = 1500081872
SOURCE_ID = 1498839574
OWNER_ID = 277441999
ROOT = Path(__file__).resolve().parents[1]


class ApiError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # Authorization must never travel to another host.
        return None


def _local_login():
    proc = subprocess.run(
        ["git", "-c", "credential.interactive=false", "credential", "fill"],
        input=f"protocol=https\nhost=github.com\nusername={OWNER}\n\n",
        text=True,
        capture_output=True,
        timeout=25,
        cwd=ROOT,
        env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GCM_GUI_PROMPT="false"),
    )
    entry = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
    if proc.returncode or entry.get("host") != "github.com" or not entry.get("password"):
        raise ApiError("Sign in to the release owner's GitHub account in Git Credential Manager.")
    return entry["password"]


class GitHub:
    def __init__(self, *, maintainer=False, allow_publish=False):
        self.write = maintainer and allow_publish
        self._token = _local_login() if maintainer else os.environ.get("GUV_ISSUES_READ_TOKEN")
        if maintainer:
            me = self.request("/user")
            if (me.get("login"), me.get("id")) != (OWNER, OWNER_ID):
                raise ApiError("Unexpected GitHub account.")
        if self.write:
            for name, number in ((PUBLIC, PUBLIC_ID), (PROJECT, SOURCE_ID)):
                repo = self.request("/repos/" + name)
                if (
                    repo.get("id") != number
                    or repo.get("full_name") != name
                    or repo.get("owner", {}).get("id") != OWNER_ID
                    or repo.get("private") is not False
                    or repo.get("visibility") != "public"
                ):
                    raise ApiError("Repository identity or visibility changed. Release stopped.")

    def request(self, path, *, method="GET", body=None, upload=None, missing=False):
        if not path.startswith("/") or "://" in path or ".." in path:
            raise ApiError("Refusing an unexpected API path.")
        if method != "GET" and not (self.write and path.startswith(BASE + "/releases")):
            raise ApiError("Publishing is disabled for this client.")
        headers = {
            "User-Agent": "GUV-Studio-Maintenance",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        url = "https://api.github.com" + path
        if upload is not None:
            if (
                method != "POST"
                or not self.write
                or not re.fullmatch(re.escape(BASE) + r"/releases/[1-9][0-9]*/assets", path)
            ):
                raise ApiError("Unexpected upload.")
            return self._upload(path, upload)
        if body is not None:
            headers["Content-Type"] = "application/json"
        for attempt in range(4):
            data = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(url, headers=headers, data=data, method=method)
            try:
                with urllib.request.build_opener(_NoRedirect()).open(req, timeout=35) as response:
                    raw = response.read(32 * 1024 * 1024 + 1)
                    if len(raw) > 32 * 1024 * 1024:
                        raise ApiError("GitHub response too large.")
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as exc:
                if missing and exc.code == 404:
                    return None
                if exc.code in (403, 429) and exc.headers.get("X-RateLimit-Remaining") == "0":
                    raise ApiError(
                        "GitHub request limit reached. Retry later or supply a read-only GUV_ISSUES_READ_TOKEN."
                    ) from None
                if exc.code < 500 or method != "GET" or attempt == 3:
                    raise ApiError(
                        f"GitHub returned HTTP {exc.code} for {method} {path.split('?')[0]}"
                    ) from None
            except (OSError, HTTPException, ValueError):
                if method != "GET" or attempt == 3:
                    raise ApiError(
                        f"GitHub connection failed for {method} {path.split('?')[0]}. Check state before retrying."
                    ) from None
            time.sleep(1 + attempt)

    def _upload(self, path, file):
        """Stream the large installer via Windows curl. No shell, config files, redirects or secrets in argv."""
        curl = Path(os.environ["WINDIR"]) / "System32/curl.exe"
        mime = {".exe": "application/octet-stream", ".json": "application/json", ".txt": "text/plain"}[
            file.suffix
        ]
        if not self._token or not re.fullmatch(r"[A-Za-z0-9_-]+", self._token):
            raise ApiError("Unexpected GitHub credential format.")
        args = [
            str(curl),
            "-q",
            "--config",
            "-",
            "--proto",
            "=https",
            "--http1.1",
            "--connect-timeout",
            "30",
            "--max-time",
            "1800",
            "--speed-limit",
            "256",
            "--speed-time",
            "150",
            "--silent",
            "--show-error",
            "--fail",
            "--header",
            "User-Agent: GUV-Studio-Maintenance",
            "--header",
            "Accept: application/vnd.github+json",
            "--header",
            "X-GitHub-Api-Version: 2022-11-28",
            "--header",
            "Content-Type: " + mime,
            "--request",
            "POST",
            "--upload-file",
            str(file),
            "https://uploads.github.com" + path + "?name=" + quote(file.name),
        ]
        result = subprocess.run(
            args,
            input=('header = "Authorization: Bearer ' + self._token + '"\n').encode("ascii"),
            capture_output=True,
            timeout=1850,
        )
        if result.returncode:
            raise ApiError(
                f"Upload interrupted (curl {result.returncode}). Verify the draft before resuming."
            )
        try:
            return json.loads(result.stdout)
        except ValueError:
            raise ApiError("Unexpected upload response. Check draft state.") from None
