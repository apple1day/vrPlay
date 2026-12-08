#!/bin/sh
# Read-only; accepts both `sh check-app-signatures.sh` and direct execution.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
command -v python3 >/dev/null 2>&1 || { echo "需要 Python 3.8+（安装 Xcode 命令行工具后重试）" >&2; exit 2; }
exec python3 -X utf8 "$ROOT/scripts/check_app_signatures.py" "$@"
