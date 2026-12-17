#!/bin/bash
# Prefer a compatible local interpreter. Always install dependencies in a private venv.
set -euo pipefail
archive=$1
installer="$(dirname "$0")/install.py"
root="$HOME/Applications/GUV Studio"
state="$root/.guv-online"
if [[ -L $root || -L $state || ( -e $root && ! -d $state ) ]]; then
    echo "安装位置已被其他文件占用，请先检查 $root。" >&2
    exit 1
fi
mkdir -p "$state"

# Resolve venv and version-manager shims to their actual CPython installation.
# Avoid the system Python shim, which may prompt to install developer tools.
probe_python() {
    "$1" -I -B -S -c '
import os, platform, sys, sysconfig
if (sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 13)
        or platform.machine() != "arm64" or sysconfig.get_config_var("Py_GIL_DISABLED")):
    sys.exit(1)
import ensurepip, tkinter, venv
if (tkinter.TclVersion, tkinter.TkVersion) != (8.6, 8.6):
    sys.exit(1)
print(os.path.realpath(sys._base_executable))
' 2>/dev/null
}

echo '正在检查本机 Apple Silicon Python 3.13 和 Tcl/Tk 8.6…'
IFS=: read -r -a search_dirs <<< "${2:-$PATH}"
search_dirs+=(
    "$state/current/runtime/bin"
    /Library/Frameworks/Python.framework/Versions/3.13/bin
    /opt/homebrew/opt/python@3.13/bin /opt/homebrew/bin /usr/local/bin
    "$HOME/.local/bin" "$HOME/.pyenv/shims"
)
tried=:
for directory in "${search_dirs[@]}"; do
    [[ $directory == /* && $directory != /usr/bin && $directory != /bin ]] || continue
    for name in python3.13 python3 python; do
        candidate="$directory/$name"
        [[ -x $candidate && ! $candidate -ef /usr/bin/python3 ]] || continue
        python=$(probe_python "$candidate") || continue
        [[ $python == /* && -x $python && $python != "$state/"* ]] || continue
        [[ $tried != *":$python:"* ]] || continue
        tried="$tried$python:"
        echo "尝试使用本机 Python：$python"
        if "$python" -I -B -S "$installer" "$archive" "$state"; then
            exit 0
        else
            status=$?
            # Only interpreter, venv or Tk failures warrant trying another Python.
            if [[ $status != 69 ]]; then
                exit "$status"
            fi
        fi
    done
done

runtime="$state/cpython-3.13.7-20250918"
if [[ ! -x "$runtime/bin/python3.13" ]]; then
    echo '未找到兼容的本机环境，正在下载备用 Python 3.13 和 Tk 8.6…'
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
else
    echo '正在复用已下载的备用 Python 和 Tk。'
fi
"$runtime/bin/python3.13" -I -B -S "$installer" "$archive" "$state"
