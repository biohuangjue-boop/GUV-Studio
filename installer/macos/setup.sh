#!/bin/bash
# Run the installer in a private, checksum-pinned Apple Silicon Python.
set -euo pipefail
root="$HOME/Applications/GUV Studio"
state="$root/.guv-online"
if [[ -L $root || -L $state || ( -e $root && ! -d $state ) ]]; then
    echo "安装位置已被其他文件占用，请先检查 $root。" >&2
    exit 1
fi
mkdir -p "$state"
runtime="$state/cpython-3.13.7-20250918"
if [[ ! -x "$runtime/bin/python3.13" ]]; then
    echo '正在获取独立 Python 3.13 和 Tk 8.6…'
    temp=$(mktemp -d "$state/.python.XXXXXXXX")
    trap 'rm -rf "$temp"' EXIT
    curl -q --fail --location --show-error --progress-bar --proto '=https' --proto-redir '=https' \
        --retry 3 --retry-all-errors --connect-timeout 20 --max-time 900 \
        --output "$temp/python.tar.gz" \
        'https://github.com/astral-sh/python-build-standalone/releases/download/20250918/cpython-3.13.7%2B20250918-aarch64-apple-darwin-install_only.tar.gz'
    expected=7f5ec658219bdb1d1142c6abab89680322166c78350a017fb0af3c869dceee41
    if [[ $(shasum -a 256 "$temp/python.tar.gz" | cut -d' ' -f1) != "$expected" ]]; then
        echo 'Python 文件校验失败，请重新安装。' >&2
        exit 1
    fi
    tar -xzf "$temp/python.tar.gz" -C "$temp"
    # A simultaneous installer can win the rename. Keep only one complete runtime.
    "$temp/python/bin/python3.13" -I -B - "$temp/python" "$runtime" <<'PY'
from pathlib import Path
import sys

source, target = map(Path, sys.argv[1:])
try:
    source.rename(target)
except OSError:
    if not (target / "bin/python3.13").is_file():
        raise
PY
fi
"$runtime/bin/python3.13" -I -B "$(dirname "$0")/install.py" "$1" "$state"
