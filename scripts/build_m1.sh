#!/bin/bash
# Invoke only inside ubcc-dev:ubuntu20.04. One complete integration build epoch.
# The helper keeps independent build/test gates running after individual failures.
set -euo pipefail
[ -f /.dockerenv ] || { echo 'Docker ubcc-dev:ubuntu20.04 required' >&2; exit 2; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 "$ROOT/scripts/phase1_build_epoch.py" "$@"
