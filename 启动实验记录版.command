#!/bin/zsh
set -eu
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  echo "请按 docs/实验记录Agent.md 创建项目虚拟环境。"
  exit 1
fi
exec .venv/bin/python -B -m guvstudio "$@"
