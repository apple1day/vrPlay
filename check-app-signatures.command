#!/bin/bash
# Finder double-click entry. Keep the result visible; never renew automatically.
ROOT="$(cd "$(dirname "$0")" && pwd)"
/bin/sh "$ROOT/check-app-signatures.sh" "$@"
status=$?
if [[ -t 0 && -t 1 ]]; then
    read -r -p "按回车关闭……" _signing_close
fi
exit "$status"
