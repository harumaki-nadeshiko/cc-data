#!/bin/bash
# Must be invoked inside the project Docker image, never on the host.
set -euo pipefail
test -f /.dockerenv || { printf '%s\n' 'Docker required' >&2; exit 1; }
ROOT="$(dirname "$(dirname "$(readlink -f "$0")")")"
OUT=/tmp/cc-ep-ru-combine-test
mkdir -p "$OUT"
g++ -std=c++17 -O2 -I"$ROOT" \
    "$ROOT/tools/ru_combine_test.cc" \
    "$ROOT/modules/ubiomodule/UBCCController.cc" \
    "$ROOT/modules/ubiomodule/ResidentDir.cc" \
    "$ROOT/modules/ubiomodule/BackstoreSchemaH64.cc" \
    "$ROOT/modules/ubiomodule/NodeAddressMap.cc" \
    "$ROOT/framework/Log.cc" -o "$OUT/test"
env -u UBCC_RU_COMBINE "$OUT/test"
for value in '' 0 1 invalid; do
    UBCC_RU_COMBINE="$value" "$OUT/test"
done
g++ -std=c++17 -O2 -I"$ROOT" "$ROOT/tools/ru_recovery_test.cc" \
    "$ROOT/modules/ubiomodule/UBCCController.cc" "$ROOT/modules/ubiomodule/ResidentDir.cc" \
    "$ROOT/modules/ubiomodule/BackstoreSchemaH64.cc" "$ROOT/modules/ubiomodule/NodeAddressMap.cc" \
    "$ROOT/framework/Log.cc" -o "$OUT/recovery"
"$OUT/recovery"
