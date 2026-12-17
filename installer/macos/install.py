"""Install a GitHub source snapshot for one macOS user. Leave active runs on their original snapshot."""

import fcntl
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1]
LOCK = HERE / "runtime.lock"
LAUNCHER = """#!/bin/bash
set -eu
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV TCL_LIBRARY TK_LIBRARY
cd -P "$(dirname "$0")/.guv-online/current/app"
exec ../runtime/bin/python -E -s -B -X utf8 -m {module} "$@"
"""
WINDOW_CHECK = """\
from guvstudio.cli import create_root
root = create_root()
root.withdraw()
root.drop_target_register("DND_Files")
root.update_idletasks()
print("Tk", root.tk.call("info", "patchlevel"), "TkDND", root.tk.call("package", "present", "tkdnd"))
root.destroy()
"""
CHECK = """\
import cv2, imagecodecs, matplotlib, numpy, scipy, tifffile, xlsxwriter, zstandard
from guvstudio import __version__
from guvstudio.desktop.window import App
print("GUV Studio", __version__)
"""


def run(*args, cwd):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "PYTHON", "DYLD_"))}
    env["PIP_CONFIG_FILE"] = os.devnull
    subprocess.run(args, check=True, cwd=cwd, env=env)


def requirements(state):
    pins = {
        line.strip().lower()
        for line in (SOURCE / "requirements.txt").read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    pins.update(
        line.strip().lower()
        for line in (SOURCE / "requirements-macos-build.txt").read_text().splitlines()
        if line.startswith("tkinterdnd2==")
    )
    data = LOCK.read_bytes()
    if {line.split()[0].lower() for line in data.decode().splitlines()} != pins:
        raise RuntimeError("源码与 Mac 依赖清单不匹配，请联系维护者更新 runtime.lock。")
    identity = sys.base_prefix
    if not Path(sys.base_prefix).is_relative_to(state):
        # Local installations may be upgraded in place. Preserve the old bundled cache key.
        identity += f"\0{sys.version}\0{Path(sys.executable).resolve()}"
    return hashlib.sha256(data + identity.encode()).hexdigest()[:20]


def environment(state):
    # Venv launch scripts embed absolute paths. Build at the final location under the installer lock.
    runtime = state / ("env-" + requirements(state))
    complete = runtime / ".ready"
    if complete.is_file():
        return runtime
    if runtime.exists():
        shutil.rmtree(runtime)
    print("正在准备独立环境，首次安装需要下载依赖…", flush=True)
    try:
        run(sys.executable, "-I", "-m", "venv", runtime, cwd=state)
    except subprocess.CalledProcessError:
        print("此 Python 无法建立虚拟环境。", file=sys.stderr)
        sys.exit(os.EX_UNAVAILABLE)
    # Framework and Homebrew builds can locate Tk outside the interpreter's lib/.
    # Only link resources known to exist in this CPython installation.
    for name, script in (("tcl8.6", "init.tcl"), ("tk8.6", "tk.tcl")):
        folder = Path(sys.base_prefix) / "lib" / name
        link = runtime / "lib" / name
        if (folder / script).is_file() and not link.exists():
            link.symlink_to(folder, target_is_directory=True)
    pip = [runtime / "bin/python", "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check"]
    run(
        *pip, "install", "--index-url", "https://pypi.org/simple", "--only-binary=:all:",
        "--no-input", "--require-hashes", "--no-deps", "--timeout", "60", "-r", LOCK, cwd=state,
    )
    run(*pip, "check", cwd=state)
    complete.touch()
    return runtime


def install(archive, state):
    with tarfile.open(archive) as package:
        revision = package.pax_headers.get("comment", "")
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise RuntimeError("无法识别 GitHub 提交号，请重新下载。")
    print(f"源码版本 {revision[:12]}", flush=True)
    runtime = environment(state)
    current = state / "current"
    # The same commit can be reinstalled with a different interpreter.
    snapshot = state / f"{revision}-{runtime.name}"
    root = state.parent
    scripts = {
        "启动 GUV Studio.command": LAUNCHER.format(module="guvstudio").encode(),
        "更新 GUV Studio.command": (HERE / "install.command").read_bytes(),
        "GUV Agent": LAUNCHER.format(module="guvstudio.agent").encode(),
    }
    with tempfile.TemporaryDirectory(prefix=".prepare-", dir=state) as temp:
        staging = Path(temp)
        if not snapshot.exists():
            candidate = staging / "snapshot"
            candidate.mkdir()
            shutil.copytree(SOURCE, candidate / "app")
            (candidate / "runtime").symlink_to(runtime, target_is_directory=True)
        else:
            candidate = snapshot
        print("正在检查启动窗口和拖放组件，首次加载可能需要几分钟…", flush=True)
        python = [candidate / "runtime/bin/python", "-E", "-s", "-B", "-X", "utf8", "-c"]
        try:
            run(*python, WINDOW_CHECK, cwd=candidate / "app")
        except subprocess.CalledProcessError:
            print("此环境的 Tk 窗口或拖放组件自检未通过。", file=sys.stderr)
            sys.exit(os.EX_UNAVAILABLE)
        run(*python, CHECK, cwd=candidate / "app")
        if candidate != snapshot:
            candidate.rename(snapshot)
        for name, data in scripts.items():
            script = staging / name
            script.write_bytes(data)
            script.chmod(0o755)
            script.replace(root / name)
        # Keep old snapshots intact for open windows and in-flight analysis workers.
        active = staging / "active"
        active.symlink_to(snapshot, target_is_directory=True)
        up_to_date = current.resolve() == snapshot
        active.replace(current)
    print("已是最新版本。" if up_to_date else "安装成功。", root, flush=True)


if __name__ == "__main__":
    archive, state = map(Path, sys.argv[1:])
    try:
        with (state / "install.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            install(archive, state)
    except BlockingIOError:
        sys.exit("另一项安装或更新正在进行，请稍后再试。")
    except (OSError, RuntimeError, subprocess.CalledProcessError, tarfile.TarError) as error:
        sys.exit(f"安装或更新未完成。请查看上方提示并重新运行安装器。{error}")
