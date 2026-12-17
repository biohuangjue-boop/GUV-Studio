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
/usr/bin/ditto -c -k --keepParent "$app" "$tmp/app.zip"
mv "$tmp/app.zip" "$archive"
/usr/bin/shasum -a 256 "$archive"
