#!/bin/sh
# Run with the project's Python 3.13 environment activated.
set -eu
cd "$(dirname "$0")"
if [ "$(uname -s)" != Darwin ]; then
    echo "Build this app on macOS." >&2
    exit 1
fi
python=${PYTHON:-python3}
arch=$("$python" -c 'import platform; print(platform.machine())')
version=$("$python" -c 'from guvstudio import __version__; print(__version__)')
cache=${GUV_BUILD_DIR:-../.guv_build/macos-$arch}
dist="$cache/dist"
"$python" -m PyInstaller --noconfirm --distpath "$dist" --workpath "$cache/build" installer/studio.spec
app="$dist/GUV Studio.app"
/usr/bin/codesign --verify --deep --strict "$app"
"$app/Contents/MacOS/GUV Agent" --version
archive="$dist/GUVStudio-$version-macOS-$arch.zip"
tmp=$(mktemp -d "$dist/.zip.XXXXXX")
trap 'rmdir "$tmp" 2>/dev/null || true' EXIT
# Archive a directory with ditto so Unicode names, links and bundle metadata survive.
"$python" - "$app" "$tmp" <<'PY'
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

app, tmp = map(Path, sys.argv[1:])
with TemporaryDirectory(dir=tmp) as staging:
    files = Path(staging)
    subprocess.run(["/usr/bin/ditto", app, files / app.name], check=True)
    for name in ("使用说明.html", "给AI的说明.md"):
        shutil.copy2(Path("viewer") / name, files / name)
    subprocess.run(["/usr/bin/ditto", "-c", "-k", files, tmp / "app.zip"], check=True)
PY
mv "$tmp/app.zip" "$archive"
/usr/bin/shasum -a 256 "$archive"
