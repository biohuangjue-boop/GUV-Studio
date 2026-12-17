#!/bin/bash
# The disk image and the installed updater use this same small bootstrap.
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV TCL_LIBRARY TK_LIBRARY
umask 077

if [[ $(uname -m) != arm64 || $(sw_vers -productVersion | cut -d. -f1) -lt 14 ]]; then
    echo '需要 Apple 芯片和 macOS 14 或更高版本。请在原生终端中运行。' >&2
    exit 1
fi
if [[ $EUID == 0 ]]; then
    echo '请以普通用户身份双击安装。' >&2
    exit 1
fi

scratch=$(mktemp -d "${TMPDIR:-/tmp}/guv-source.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
trap 'exit 1' HUP INT TERM

echo '正在从 GitHub 获取 GUV Studio 主分支源码…'
curl -q --fail --location --show-error --silent --proto '=https' --proto-redir '=https' \
    --retry 3 --connect-timeout 20 --max-time 180 \
    --output "$scratch/source.tar.gz" \
    'https://codeload.github.com/biohuangjue-boop/GUV-Studio/tar.gz/refs/heads/main'
tar -xzf "$scratch/source.tar.gz" -C "$scratch"
setup="$scratch/GUV-Studio-main/installer/macos/setup.sh"
if [[ ! -f $setup ]]; then
    echo '下载的源码缺少 Mac 安装程序，请稍后重试。' >&2
    exit 1
fi
/bin/bash "$setup" "$scratch/source.tar.gz"
if [[ ${1:-} != --no-open ]]; then
    open -R "$HOME/Applications/GUV Studio/启动 GUV Studio.command"
    "$HOME/Applications/GUV Studio/启动 GUV Studio.command"
fi
