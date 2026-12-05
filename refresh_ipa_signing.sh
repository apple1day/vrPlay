#!/bin/bash
# Also accept `sh refresh_ipa_signing.sh` on shells that are not Bash.
if [ -z "${BASH_VERSION:-}" ]; then
    exec /bin/bash "$0" "$@"
fi
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
exec /bin/bash "$ROOT/install_ipa_auto.sh" --force-refresh "$@"
