"""Prepare, stage or publish an approved Windows release. Never uploads a workspace or source archive."""

import argparse
import base64
import json
import os
import re
import subprocess
from pathlib import Path
from zipfile import ZipFile

from guvstudio import __version__, updates
from package_setup import digest, verify_installer
from tools.github_api import BASE, PROJECT, PUBLIC, ROOT, ApiError, GitHub

TAG = "v" + __version__
HASH_FILE = "GUVStudio-SHA256.txt"
ASSETS = (updates.SETUP, updates.MANIFEST, HASH_FILE)
NOTES = ROOT / "tools" / "notes" / f"{__version__}.txt"


def require(test, message):
    if not test:
        raise ApiError(message)


def privacy_check(installer):
    forbidden = (b"ghp_", b"github_pat_", b"-----BEGIN PRIVATE KEY-----", b"-----BEGIN RSA PRIVATE KEY-----")
    local_paths = [str(Path.home()), str(ROOT.parent)]
    local = tuple(
        s.encode(enc) for p in local_paths for s in (p, p.replace("\\", "/")) for enc in ("utf-8", "utf-16le")
    )
    with ZipFile(installer) as archive:
        for item in archive.infolist():
            name = item.filename.lower()
            if (
                name.startswith((".git/", "tools/", "tests/", "_internal/tools/"))
                or name.endswith(
                    (
                        ".czi",
                        ".tif",
                        ".tiff",
                        ".nd2",
                        ".lif",
                        ".csv",
                        ".xlsx",
                        ".env",
                        ".token",
                        ".pfx",
                        ".key",
                        ".pem",
                        ".sqlite",
                    )
                )
                or "guv待复核_" in name
                or "/data/study.js" in name
            ):
                raise ApiError("Unexpected data or development file in release: " + item.filename)
            data = archive.read(item)
            if any(part in data for part in local) or any(value in data for value in forbidden):
                raise ApiError("Potential local path or credential in release: " + item.filename)
    print("Distribution privacy checks passed.", flush=True)


def prepare(folder):
    require(PUBLIC == updates.REPOSITORY, "Update repository configuration mismatch.")
    exe = folder / updates.SETUP
    stem = "GUVStudio-" + __version__
    value = digest(exe)
    require(value == digest(folder / (stem + "-Setup-x64.exe")), "Versioned installer and alias mismatch.")
    require(
        f"{value}  {updates.SETUP}" in (folder / (stem + "-SHA256.txt")).read_text("ascii").splitlines(),
        "Checksum mismatch.",
    )
    verify_installer(exe)
    privacy_check(exe)
    notes = NOTES.read_text("utf-8-sig").strip()
    require(
        notes
        and len(notes) <= 1500
        and not re.search(r"(?i)(?:https?:|[a-z]:[\\/]|github_pat_|ghp_|@[a-zA-Z])", notes),
        "Check public release notes.",
    )
    info = updates.Release(__version__, exe.stat().st_size, value, notes)
    payload = base64.b64encode(updates.manifest_payload(info)).decode("ascii")
    signed = subprocess.run(
        [
            "powershell.exe",
            "-NonInteractive",
            "-NoProfile",
            "-File",
            str(ROOT / "tools/sign-release.ps1"),
            "-Payload",
            payload,
        ],
        capture_output=True,
        timeout=35,
        cwd=ROOT,
    )
    require(
        signed.returncode == 0,
        "Signing failed. Use the release owner's Windows account with the original CNG key.",
    )
    manifest = (
        json.dumps(
            {"payload": payload, "signature": signed.stdout.decode("ascii").strip()}, indent=2
        ).encode()
        + b"\n"
    )
    require(updates.parse_manifest(manifest) == info, "Failed to verify signed update manifest.")
    for file, data in (
        (folder / updates.MANIFEST, manifest),
        (folder / HASH_FILE, f"{value}  {updates.SETUP}\n".encode("ascii")),
    ):
        if file.exists():
            require(file.read_bytes() == data, "Prepared files changed. Use a new release directory.")
        else:
            with file.open("xb") as f:
                f.write(data)
    print(f"Verified {TAG}  {value}", flush=True)


def public_text(info):
    return (
        f"**[下载 GUV Studio {info.version} · Windows x64]({info.url})**\n\n"
        + info.notes
        + "\n\n"
        + "首次使用请双击下载的 EXE 并点「安装」。早期版本请先关闭旧程序，再覆盖安装。无需 Git、Python 或 GitHub 账号。\n\n"
        + "1.54.0 起，安装版可在首页点「检查更新」。从 1.57.0 起，可在此开启启动检查。默认关闭，每 24 小时最多检查一次，确认后才安装。请先保存复核修改并等待任务完成。\n\n"
        + f"[报告问题或提建议]({updates.FEEDBACK})。反馈区公开，请勿上传原图、样本名、完整日志或个人路径。\n\n"
        + "安装包暂未使用 Windows 代码签名证书。请核对来源和 SHA-256。软件内更新会另行验证发行签名。\n\n"
        + f"SHA-256  \n`{info.sha256}`\n\n"
        + "GitHub 自动生成的 Source code 压缩包只包含发布说明和反馈模板。"
    )


def check_source():
    def git(*argv):
        return subprocess.check_output(
            ["git", "-c", "credential.interactive=false", *argv],
            cwd=ROOT,
            text=True,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never"),
            timeout=90,
        ).strip()

    require(not git("status", "--porcelain"), "Commit and check the release source first.")
    head = git("rev-parse", "HEAD")
    require(git("rev-parse", TAG + "^{}") == head, "Source tag mismatch.")
    refs = git(
        "ls-remote", "https://github.com/" + PROJECT + ".git", "refs/heads/main", "refs/tags/" + TAG + "^{}"
    )
    require(
        {r for r in refs.splitlines()} == {head + "\trefs/heads/main", head + "\trefs/tags/" + TAG + "^{}"},
        "Remote source release tag mismatch.",
    )


def check_asset(asset, path):
    require(
        asset["name"] == path.name
        and asset["state"] == "uploaded"
        and asset["size"] == path.stat().st_size
        and asset.get("digest") == "sha256:" + digest(path),
        "Missing or mismatched GitHub asset: " + path.name,
    )


def submit(folder, publish):
    info = updates.parse_manifest((folder / updates.MANIFEST).read_bytes())
    require(
        info.version == __version__ and info.notes == NOTES.read_text("utf-8-sig").strip(),
        "Manifest not prepared for this version.",
    )
    updates.verify_file(folder / updates.SETUP, info)
    require(
        (folder / HASH_FILE).read_bytes() == f"{info.sha256}  {updates.SETUP}\n".encode("ascii"),
        "Wrong hash file.",
    )
    require(not any((folder / name).is_symlink() for name in ASSETS), "Use regular files for release assets.")
    if publish:
        check_source()
    api = GitHub(maintainer=True, allow_publish=True)
    last = api.request(BASE + "/releases/latest", missing=True)
    if last:
        require(
            last["tag_name"].startswith("v") and info.newer(last["tag_name"][1:]),
            "Not newer than the published version.",
        )
    releases = api.request(BASE + "/releases?per_page=100")
    matches = [item for item in releases if item["tag_name"] == TAG]
    require(len(matches) <= 1, "Ambiguous existing release.")
    body = public_text(info)
    if matches:
        draft = matches[0]
    else:
        require(not publish, "Upload a draft first.")
        draft = api.request(
            BASE + "/releases",
            method="POST",
            body=dict(
                tag_name=TAG,
                target_commitish="main",
                name="GUV Studio " + __version__ + " · Windows x64",
                body=body,
                draft=True,
                prerelease=False,
            ),
        )
    require(
        draft["draft"] and not draft["prerelease"] and draft["body"].replace("\r\n", "\n") == body,
        "Refusing to change an existing release.",
    )
    path = BASE + "/releases/" + str(int(draft["id"]))
    print("Draft", draft["id"], flush=True)
    existing = {i["name"]: i for i in draft["assets"]}
    require(set(existing) <= set(ASSETS), "Unexpected asset in draft.")
    for name in ASSETS:
        file = folder / name
        asset = existing.get(name)
        if not asset:
            require(not publish, "Draft incomplete. Resume --draft.")
            print("Uploading", name, file.stat().st_size, flush=True)
            asset = api.request(path + "/assets", method="POST", upload=file)
        check_asset(asset, file)
        print("Remote SHA-256 verified", name, flush=True)
    current = api.request(path)
    require(
        current["draft"]
        and current["tag_name"] == TAG
        and current["body"].replace("\r\n", "\n") == body
        and {x["name"] for x in current["assets"]} == set(ASSETS),
        "Draft changed during verification.",
    )
    for item in current["assets"]:
        check_asset(item, folder / item["name"])
    if publish:
        result = api.request(
            path, method="PATCH", body=dict(draft=False, prerelease=False, make_latest="true")
        )
        require(not result["draft"] and result["tag_name"] == TAG, "Verify release state on GitHub.")
        print(result["html_url"])
    else:
        print("Verified draft. Publish only after approval.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--prepare", action="store_true", help="Verify and sign locally, offline")
    action.add_argument("--draft", action="store_true", help="Upload three verified assets to a draft")
    action.add_argument(
        "--publish", action="store_true", help="Publish an existing, approved and verified draft"
    )
    args = parser.parse_args()
    folder = args.folder.resolve(strict=True)
    if args.prepare:
        prepare(folder)
    else:
        submit(folder, args.publish)


if __name__ == "__main__":
    try:
        main()
    except (ApiError, updates.UpdateError) as error:
        raise SystemExit(str(error)) from None
