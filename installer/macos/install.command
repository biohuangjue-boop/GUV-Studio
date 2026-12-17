#!/bin/bash
# Shared by the Terminal install, a checked-out repository and the Finder updater.
set -euo pipefail

archive_commit() {
    git -C "$1" archive --format=tar.gz --prefix=GUV-Studio-main/ \
        --output="$scratch/source.tar.gz" HEAD
}

fetch_source() {
    # Apple's git shim may otherwise prompt to install developer tools.
    if xcode-select -p >/dev/null 2>&1 && git --version >/dev/null 2>&1; then
        echo '正在通过 Git 克隆 GUV Studio 主分支…'
        if GIT_TERMINAL_PROMPT=0 git -c credential.helper= clone --quiet --depth=1 \
            --single-branch --branch main --no-checkout \
            https://github.com/biohuangjue-boop/GUV-Studio.git "$scratch/repo" \
            && archive_commit "$scratch/repo"; then
            return
        fi
        echo 'Git 获取失败，正在切换到 GitHub 源码下载…' >&2
    fi
    echo '正在从 GitHub 下载主分支源码…'
    curl -q --fail --location --show-error --silent --proto '=https' --proto-redir '=https' \
        --retry 3 --retry-all-errors --connect-timeout 20 --max-time 180 \
        --output "$scratch/source.tar.gz" \
        'https://codeload.github.com/biohuangjue-boop/GUV-Studio/tar.gz/refs/heads/main'
}

main() {
    local python_search_path=$PATH
    export PATH=/usr/bin:/bin:/usr/sbin:/sbin
    unset PYTHONPATH PYTHONHOME VIRTUAL_ENV TCL_LIBRARY TK_LIBRARY __PYVENV_LAUNCHER__
    umask 077
    local from_clone=no launch=yes option setup repo
    for option in "$@"; do
        case "$option" in
            --from-clone) from_clone=yes ;;
            --no-open) launch=no ;;
            *) echo "未知参数 $option" >&2; return 2 ;;
        esac
    done
    if [[ $(uname -m) != arm64 || $(sw_vers -productVersion | cut -d. -f1) -lt 14 ]]; then
        echo '需要 Apple 芯片和 macOS 14 或更高版本。请在原生终端中运行。' >&2
        return 1
    fi
    if [[ $EUID == 0 ]]; then
        echo '请用普通用户安装，无需 sudo。' >&2
        return 1
    fi

    scratch=$(mktemp -d "${TMPDIR:-/tmp}/guv-source.XXXXXXXX")
    trap 'rm -rf "$scratch"' EXIT
    trap 'exit 1' HUP INT TERM
    if [[ $from_clone == yes ]]; then
        repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)
        echo '正在使用本地 Git 仓库的当前提交…'
        archive_commit "$repo"
    else
        fetch_source
    fi
    tar -xzf "$scratch/source.tar.gz" -C "$scratch"
    setup="$scratch/GUV-Studio-main/installer/macos/setup.sh"
    if [[ ! -f $setup ]]; then
        echo '下载的源码缺少 Mac 安装程序，请稍后重试。' >&2
        return 1
    fi
    /bin/bash "$setup" "$scratch/source.tar.gz" "$python_search_path"
    if [[ $launch == yes ]]; then
        open -R "$HOME/Applications/GUV Studio/启动 GUV Studio.command" || true
        "$HOME/Applications/GUV Studio/启动 GUV Studio.command"
    fi
}

# Do not begin installation before the complete function definitions have arrived.
main "$@"
