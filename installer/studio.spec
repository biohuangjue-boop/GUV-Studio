# -*- mode: python ; coding: utf-8 -*-
"""One shared runtime, two entry points. Only the agent inherits standard streams."""

import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

root = Path(SPECPATH).resolve().parent
icon = str(root / "installer/guv.ico")
excluded = "PyQt6 PySide6 IPython pandas torch jax jaxlib pyarrow ipykernel jupyter_client nbformat numba llvmlite cryptography aiohttp dask numexpr boto3 google.cloud scipy.special._precompute zarr imagecodecs._jetraw imagecodecs._jpegxs".split()
a = Analysis(
    [str(root / "app.py"), str(root / "installer/agent_entry.py")],
    pathex=[str(root)],
    binaries=collect_dynamic_libs("imagecodecs"),
    datas=[(str(root / "viewer"), "viewer"), (icon, "."), (str(root / "docs/Agent接口.md"), ".")]
    + collect_data_files("imagecodecs"),
    hiddenimports=["zstandard", *collect_submodules("guvstudio"), *collect_submodules("imagecodecs")],
    excludes=excluded,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)


def build_program(name, entry, console):
    scripts = [s for s in a.scripts if s[0] not in {"app", "agent_entry"} or s[0] == entry]
    assert scripts[-1][0] == entry, scripts
    return EXE(
        pyz,
        scripts,
        [],
        exclude_binaries=True,
        name=name,
        console=console,
        debug=False,
        strip=False,
        upx=False,
        icon=icon,
    )


desktop = build_program("GUV Studio", "app", False)
agent = build_program("GUV Agent", "agent_entry", True)
# Bundled Matplotlib tutorials contain unrelated sample images and CSVs.
runtime_data = [
    item for item in a.datas
    if not item[0].replace("\\", "/").startswith("matplotlib/mpl-data/sample_data/")
]
coll = COLLECT(desktop, agent, a.binaries, runtime_data, strip=False, upx=False, name="GUV Studio")

if sys.platform == "darwin":
    from runpy import run_path

    version = run_path(str(root / "guvstudio/__init__.py"))["__version__"]

    app = BUNDLE(
        desktop,
        coll,
        name="GUV Studio.app",
        icon=icon,
        version=version,
        bundle_identifier="com.github.biohuangjue-boop.guvstudio",
        info_plist={
            "CFBundleVersion": version,
            "LSMinimumSystemVersion": "14.0",
            "NSHighResolutionCapable": True,
            "LSBackgroundOnly": False,
        },
    )
