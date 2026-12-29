"""Check a release environment, package the frozen app, or verify an installer offline."""

import argparse
import ast
import hashlib
import io
import marshal
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from types import CodeType
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

PROJECT = Path(__file__).resolve().parent
TRAILER = struct.Struct("<q8s")
MAGIC = b"GUVZIP01"
ENTRY = "GUV Studio.exe"
AGENT_ENTRY = "GUV Agent.exe"
INSTALLER = PROJECT / "installer"


def release_version():
    """Read the version without importing the application or any optional dependencies."""
    tree = ast.parse((PROJECT / "guvstudio/__init__.py").read_text("utf-8-sig"))
    versions = [
        ast.literal_eval(n.value)
        for n in tree.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__version__" for t in n.targets)
    ]
    if len(versions) != 1 or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", versions[0]):
        raise ValueError("Expected one three-part release version in guvstudio/__init__.py")
    return versions[0]


def pins():
    for file in ("requirements.txt", "requirements-build.txt"):
        for line in (PROJECT / file).read_text("utf-8-sig").splitlines():
            line = line.split("#", 1)[0].strip()
            if line and not line.startswith("-r "):
                name, version = line.split("==")
                yield name.lower(), version


def check_environment():
    """Run before PyInstaller so a missing optional TIFF codec cannot go unnoticed."""
    problems = []
    if (
        sys.platform != "win32"
        or sys.implementation.name != "cpython"
        or sys.version_info[:2] != (3, 13)
        or struct.calcsize("P") != 8
    ):
        problems.append("Expected Windows x64 and CPython 3.13.")
    for name, expected in pins():
        try:
            actual = metadata.version(name)
        except metadata.PackageNotFoundError:
            actual = "missing"
        if actual != expected:
            problems.append(f"{name}=={expected} required, got {actual}")
    version = release_version()
    for file in [
        INSTALLER / "Setup.cs",
        INSTALLER / "agent_entry.py",
        INSTALLER / "studio.spec",
        INSTALLER / "guv.ico",
        INSTALLER / "setup.manifest",
        PROJECT / "app.py",
        PROJECT / "viewer/index.html",
        PROJECT / "viewer/library.html",
        PROJECT / "viewer/library.js",
        PROJECT / "viewer/library.css",
        PROJECT / "viewer/experiment_template.js",
        PROJECT / "viewer/experiment_template.css",
        PROJECT / "viewer/experiment_review.js",
        PROJECT / "viewer/experiment_review.css",
        PROJECT / "viewer/membrane_profile.css",
        PROJECT / "viewer/阅读说明.md",
        PROJECT / "viewer/使用说明.html",
        PROJECT / "viewer/Guide.html",
        PROJECT / "viewer/给AI的说明.md",
        PROJECT / "viewer/GUV-Agent-Quickstart.md",
        PROJECT / "viewer/study_stream.js",
        PROJECT / "docs/Agent接口.md",
    ]:
        if not file.is_file():
            problems.append(f"Missing build input: {file}")
    if "AssemblyVersion(" in (INSTALLER / "Setup.cs").read_text("utf-8-sig"):
        problems.append("Installer version is generated automatically. Remove any second AssemblyVersion.")
    if problems:
        raise RuntimeError(
            "Release preflight failed. Use requirements-build.txt.\n  " + "\n  ".join(problems)
        )
    import tkinter

    import cv2
    import imagecodecs
    import numpy as np
    import tifffile
    import zstandard

    for module in (imagecodecs, tifffile):
        if module.__version__ != metadata.version(module.__name__):
            raise RuntimeError(f"Unexpected module on sys.path: {module.__file__}")
    if not cv2.version.contrib or cv2.version.opencv_version != metadata.version("opencv-contrib-python"):
        raise RuntimeError("Unexpected cv2 binary. Use only the pinned opencv-contrib-python wheel.")
    codec_root = Path(imagecodecs.__file__).parent
    for name in ("_imcd", "_shared", "_jpeg8", "_deflate", "_zstd"):
        if not (codec_root / f"{name}.cp313-win_amd64.pyd").is_file():
            raise RuntimeError(f"Incomplete imagecodecs wheel: {name} missing in {codec_root}")
    # Exercise the actual decoder path used by multi-channel scan TIFFs.
    src = np.arange(4096, dtype=np.uint16).reshape(64, 64)
    stream = io.BytesIO()
    tifffile.imwrite(stream, src, compression="lzw")
    stream.seek(0)
    if not np.array_equal(tifffile.imread(stream), src):
        raise RuntimeError("LZW TIFF round trip failed.")
    if not cv2.videoio_registry.hasBackend(cv2.CAP_FFMPEG):
        raise RuntimeError("The OpenCV FFmpeg video backend is unavailable.")
    print(
        f"Ready: GUV Studio {version}, Python {sys.version.split()[0]}, "
        f"Tcl {tkinter.Tcl().eval('info patchlevel')}, imagecodecs {imagecodecs.__version__}, "
        f"zstandard {zstandard.__version__}, LZW TIFF and FFmpeg OK."
    )


def notices(output):
    output.mkdir(exist_ok=True)
    for name, _ in pins():
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        for i, path in enumerate(dist.files or []):
            filename = path.name.lower()
            if filename.startswith(("license", "licence", "copying", "notice")) and "dist-info" in str(path):
                source = Path(dist.locate_file(path))
                if source.is_file():
                    shutil.copy2(source, output / f"{name}-{i}-{path.name}")
    python_base = Path(sys.base_prefix)
    for name, path in [
        ("Python-LICENSE.txt", python_base / "LICENSE.txt"),
        ("Tcl-license.terms", python_base / "tcl/tcl8.6/license.terms"),
        ("Tk-license.terms", python_base / "tcl/tk8.6/license.terms"),
    ]:
        if path.is_file():
            shutil.copy2(path, output / name)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def members(root):
    return {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}


def check_runtime(names, *, legacy=False):
    required = {
        ENTRY,
        "_internal/python313.dll",
        "_internal/tcl86t.dll",
        "_internal/tk86t.dll",
        "_internal/guv.ico",
        "_internal/cv2/cv2.pyd",
        "_internal/viewer/viewer.js",
        "_internal/viewer/GUV预览.html",
        "_internal/viewer/index.html",
    }
    if not legacy:
        required.update({AGENT_ENTRY, "_internal/Agent接口.md"})
    required.update(
        f"_internal/imagecodecs/{name}.cp313-win_amd64.pyd"
        for name in ("_imcd", "_shared", "_jpeg8", "_deflate", "_zstd")
    )
    for name in sorted(required):
        if name not in names:
            raise ValueError(f"Missing frozen file: {name}")
    if not any(n.startswith("_internal/cv2/opencv_videoio_ffmpeg") for n in names):
        raise ValueError("Missing OpenCV FFmpeg backend.")


def check_distribution(distribution):
    """Compare the freeze to the current source tree without executing the frozen app."""
    from PyInstaller.archive.readers import CArchiveReader

    check_runtime(members(distribution))
    for guide in ("使用说明.html", "Guide.html", "给AI的说明.md", "GUV-Agent-Quickstart.md"):
        if digest(distribution / guide) != digest(PROJECT / "viewer" / guide):
            raise ValueError(f"Missing or stale top-level documentation: {guide}")
    runtime = distribution / "_internal"
    for name, path in members(PROJECT / "viewer").items():
        if digest(path) != digest(runtime / "viewer" / name):
            raise ValueError(f"Stale viewer resource: {name}")
    if digest(PROJECT / "docs/Agent接口.md") != digest(runtime / "Agent接口.md"):
        raise ValueError("Stale agent manual")
    if digest(INSTALLER / "guv.ico") != digest(runtime / "guv.ico"):
        raise ValueError("Stale guv.ico")
    for executable, entry, path in (
        (ENTRY, "app", PROJECT / "app.py"),
        (AGENT_ENTRY, "agent_entry", INSTALLER / "agent_entry.py"),
    ):
        check_program(distribution / executable, entry, path, CArchiveReader)


def check_program(executable, entry, script, reader):
    exe = reader(str(executable))
    pyz = exe.open_embedded_archive("PYZ.pyz")
    modules = {}
    for p in (PROJECT / "guvstudio").rglob("*.py"):
        if p.stem == "__main__":
            continue
        key = p.relative_to(PROJECT).with_suffix("").parts
        modules[".".join(key[:-1] if key[-1] == "__init__" else key)] = p
    expected = set(modules) | {"imagecodecs", "imagecodecs.imagecodecs", "tifffile", "zstandard"}
    missing = expected - pyz.toc.keys()
    if entry not in exe.toc:
        missing.add(entry)
    if any(other in exe.toc for other in {"app", "agent_entry"} - {entry}):
        raise ValueError("More than one program entry point in the same executable.")
    if missing:
        raise ValueError(f"Missing frozen modules: {sorted(missing)}")

    def fingerprint(code):
        if not isinstance(code, CodeType):
            return code
        return (
            code.co_name,
            code.co_qualname,
            code.co_argcount,
            code.co_posonlyargcount,
            code.co_kwonlyargcount,
            code.co_flags,
            code.co_code,
            code.co_names,
            code.co_varnames,
            code.co_cellvars,
            code.co_freevars,
            code.co_exceptiontable,
            tuple(map(fingerprint, code.co_consts)),
        )

    for name, path in [*modules.items(), (entry, script)]:
        frozen = marshal.loads(exe.extract(entry)) if name == entry else pyz.extract(name)
        actual = compile(path.read_bytes(), path.name, "exec", dont_inherit=True, optimize=0)
        if fingerprint(frozen) != fingerprint(actual):
            raise ValueError(f"Outdated frozen code: {name}")
    print(f"Checked {executable.name} and {len(modules) + 1} application modules.")


def verify_installer(target, distribution=None):
    """Check Setup.cs's trailer and every member, reading directly from the EXE."""
    with target.open("rb") as f:
        if f.read(2) != b"MZ":
            raise ValueError("Missing installer stub.")
        f.seek(-TRAILER.size, 2)
        length, magic = TRAILER.unpack(f.read(TRAILER.size))
        offset = f.tell() - TRAILER.size - length
        if magic != MAGIC or length <= 0 or offset <= 0:
            raise ValueError("Invalid GUVZIP01 trailer.")
    source = members(distribution) if distribution is not None else None
    with ZipFile(target) as archive:
        names = set(archive.namelist())
        old = re.fullmatch(r"GUVStudio-([0-9]+\.[0-9]+\.[0-9]+)-Setup-x64\.exe", target.name)
        legacy = source is None and old is not None and tuple(map(int, old[1].split("."))) < (1, 53, 0)
        check_runtime(names, legacy=legacy)
        if min(i.header_offset for i in archive.infolist()) != offset:
            raise ValueError("Incorrect payload offset.")
        if len({name.casefold() for name in names}) != len(archive.infolist()):
            raise ValueError("Duplicate Windows file name in installer.")
        if source is not None and names != source.keys():
            raise ValueError("Installer contents differ from the frozen folder.")
        for name in names:
            path = PureWindowsPath(name)
            if path.anchor or ".." in path.parts or ":" in name:
                raise ValueError(f"Invalid installer path: {name}")
            with archive.open(name) as data:
                # Reading to EOF verifies ZIP CRC even without the optional source tree.
                actual = hashlib.file_digest(data, "sha256").hexdigest()
            if source is not None and actual != digest(source[name]):
                raise ValueError(f"Installer member mismatch: {name}")
    print(f"Verified {len(names)} files, {target.stat().st_size / 2**20:.1f} MiB, SHA256 {digest(target)}")


def _publish_all(products, output):
    """Prepare outside the public folder, restore all previous files if a rename fails."""
    output = Path(output)
    if len({name.casefold() for name in products}) != len(products):
        raise ValueError("Conflicting Windows release names.")
    for name, path in products.items():
        if PureWindowsPath(name).name != name or not path.is_file():
            raise ValueError(f"Invalid release member {name}")
        existing = output / name
        if existing.exists() and not existing.is_file() or existing.is_symlink():
            raise ValueError(f"Refusing to replace a directory or link: {existing}")
    # The caller creates the staging directory on the same volume.
    replaced = []
    try:
        for name, path in products.items():
            dest = output / name
            backup = path.with_name(path.name + ".previous")
            if dest.exists():
                dest.replace(backup)
            replaced.append((dest, backup))
            path.replace(dest)
    except BaseException:
        for dest, backup in reversed(replaced):
            if backup.exists():
                backup.replace(dest)
            else:
                dest.unlink(missing_ok=True)
        raise


def manual(version):
    text = (PROJECT / "viewer/阅读说明.md").read_text("utf-8-sig")
    return (
        f"GUV Studio {version}    Windows 64 位\n\n"
        f"安装版\n关闭正在使用的 GUV Studio，把 GUVStudio-{version}-Setup-x64.exe 发给同伴即可。"
        "无需另外安装 Python。安装包无 Windows 代码签名，请核对来源和 SHA-256。\n\n"
        f"便携版\n将 GUVStudio-{version}-Portable-x64.zip 完整解压，双击 GUV Studio.exe，保留同目录的 _internal。\n\n"
        "在首页点击「使用说明」或按 F1。右上角切换语言。便携版也能直接打开 使用说明.html 或 Guide.html。\n\n"
        + re.sub(r"(?m)^#{1,4} ", "", text)
    )


def build(distribution, stub, target, *, alias=None, release=False):
    distribution, stub, target = map(Path, (distribution, stub, target))
    if target.resolve().is_relative_to(distribution.resolve()):
        raise ValueError("Installer output must be outside the frozen folder.")
    if alias and (alias.resolve().parent != target.resolve().parent or alias.resolve() == target.resolve()):
        raise ValueError("Use a distinct installer alias in the same output folder.")
    version = release_version()
    for guide in ("使用说明.html", "Guide.html", "给AI的说明.md", "GUV-Agent-Quickstart.md"):
        shutil.copy2(PROJECT / "viewer" / guide, distribution / guide)
    check_distribution(distribution)
    notices(distribution / "third-party-notices")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".guv-setup-", dir=target.parent) as folder:
        root = Path(folder)
        payload = root / "portable.zip"
        with ZipFile(payload, "w", ZIP_DEFLATED, compresslevel=6) as archive:
            for name, path in sorted(members(distribution).items()):
                archive.write(path, name)
        temp = root / "setup.exe"
        with temp.open("wb") as out:
            for path in (stub, payload):
                with path.open("rb") as source:
                    shutil.copyfileobj(source, out)
            out.write(TRAILER.pack(payload.stat().st_size, MAGIC))
        verify_installer(temp, distribution)
        products = {target.name: temp}
        if release:
            products[f"GUVStudio-{version}-Portable-x64.zip"] = payload
        if alias:
            duplicate = root / "alias.exe"
            shutil.copyfile(temp, duplicate)
            if digest(temp) != digest(duplicate):
                raise ValueError("Installer copy mismatch.")
            products[alias.name] = duplicate
        if release:
            checks = root / "checks.txt"
            checks.write_text(
                "".join(f"{digest(path)}  {name}\n" for name, path in products.items()), "ascii"
            )
            products[f"GUVStudio-{version}-SHA256.txt"] = checks
            guide = root / "guide.txt"
            guide.write_text(manual(version), "utf-8-sig")
            products["使用说明.txt"] = guide
        _publish_all(products, target.parent)
        for name in products:
            print(target.parent / name)


def build_release(output, cache, keep):
    """A clean, isolated PyInstaller tree for each build. No inherited release files."""
    check_environment()
    version = release_version()
    stem = f"GUVStudio-{version}"
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not compiler.is_file():
        raise FileNotFoundError(compiler)
    output = Path(output).resolve()
    cache = Path(cache).resolve()
    cache.mkdir(exist_ok=True, parents=True)
    work = Path(tempfile.mkdtemp(prefix="freeze-", dir=cache))
    if output.is_relative_to(work):
        raise ValueError("Release directory would be inside the temporary build.")
    env = dict(
        os.environ,
        PYINSTALLER_CONFIG_DIR=str(work / "cache"),
        PYTHONUTF8="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    try:
        icon = INSTALLER / "guv.ico"
        info = work / "Version.cs"
        info.write_text(f'[assembly: System.Reflection.AssemblyVersion("{version}.0")]\n', "utf8")
        stub = work / "installer-stub.exe"
        subprocess.run(
            [
                str(compiler),
                "/nologo",
                "/codepage:65001",
                "/target:winexe",
                "/platform:x64",
                "/optimize+",
                f"/out:{stub}",
                f"/win32manifest:{INSTALLER / 'setup.manifest'}",
                f"/win32icon:{icon}",
                "/reference:System.Windows.Forms.dll,System.Drawing.dll,System.IO.Compression.dll,System.IO.Compression.FileSystem.dll,Microsoft.CSharp.dll",
                str(INSTALLER / "Setup.cs"),
                str(info),
            ],
            check=True,
            env=env,
            cwd=PROJECT,
        )
        args = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--workpath",
            str(work / "pyi"),
            "--distpath",
            str(work / "dist"),
            str(INSTALLER / "studio.spec"),
        ]
        subprocess.run(args, check=True, env=env, cwd=PROJECT)
        build(
            work / "dist/GUV Studio",
            stub,
            output / (stem + "-Setup-x64.exe"),
            alias=output / "GUVStudio-Setup-x64.exe",
            release=True,
        )
    finally:
        if keep:
            print("Frozen build directory:", work)
        elif (
            work.resolve().parent == cache
            and work.parent == cache
            and work.name.startswith("freeze-")
            and not work.is_symlink()
            and not work.is_junction()
        ):
            shutil.rmtree(work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true")
    action.add_argument("--version", action="version", version=release_version())
    action.add_argument("--verify", type=Path, metavar="INSTALLER")
    action.add_argument("--check-dist", type=Path, metavar="FOLDER")
    action.add_argument("--release", type=Path, metavar="OUTPUT")
    action.add_argument("--alias", type=Path, metavar="EXE")
    parser.add_argument("--distribution", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--keep-build", action="store_true")
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args()
    if args.distribution and not args.verify:
        parser.error("--distribution requires --verify")
    if (args.keep_build or args.cache) and not args.release:
        parser.error("--keep-build and --cache require --release")
    if args.paths and (args.check or args.verify or args.check_dist or args.release):
        parser.error("Only the direct package command takes positional arguments.")
    if args.check:
        check_environment()
    elif args.verify:
        verify_installer(args.verify, args.distribution)
    elif args.release:
        build_release(args.release, args.cache or PROJECT.parent / ".guv_build/current", args.keep_build)
    elif args.check_dist:
        check_distribution(args.check_dist)
    elif len(args.paths) == 3:
        build(*args.paths, alias=args.alias)
    else:
        parser.error("Expected DISTRIBUTION STUB TARGET")


if __name__ == "__main__":
    try:
        main()
    except (BadZipFile, ImportError, OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None
