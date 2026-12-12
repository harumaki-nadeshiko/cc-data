#!/bin/bash
set -euo pipefail
test -f /.dockerenv
ROOT="$(dirname "$(dirname "$(dirname "$(readlink -f "$0")")")")"
OUT="$ROOT/build/tigon/existing-sharer-ru-20261113/systematic-tests-$(date +%s)"
mkdir "$OUT"
COMMON=("$ROOT/modules/ubiomodule/ResidentDir.cc" "$ROOT/modules/ubiomodule/BackstoreSchemaH64.cc" "$ROOT/modules/ubiomodule/NodeAddressMap.cc" "$ROOT/framework/Log.cc")
INC=(-I"$ROOT" -I"$ROOT/modules/ubiomodule" -I"$ROOT/modules/ubiomodule/mem/ruby" -I"$ROOT/thirdparty/zeromq/include")
g++ -std=c++17 -O2 "${INC[@]}" "$ROOT/tools/atomic_turn_owner_test.cc" "$ROOT/modules/ubiomodule/UBCCController.cc" "${COMMON[@]}" -o "$OUT/controller"
"$OUT/controller" > "$OUT/controller.log" 2>&1
OLD="$ROOT/build/tigon/existing-sharer-ru-20261113/candidate09"
g++ -std=c++17 -O2 -I"$OLD" "${INC[@]}" "$ROOT/tools/atomic_turn_owner_test.cc" "$OLD/modules/ubiomodule/UBCCController.cc" "${COMMON[@]}" -o "$OUT/controller-old"
set +e
"$OUT/controller-old" > "$OUT/controller-old.log" 2>&1
RC=$?
set -e
test "$RC" -eq 134
python3 -c 'from pathlib import Path; import sys; assert "grant && grant->reqId==77" in Path(sys.argv[1]).read_text()' "$OUT/controller-old.log"
for version in new old; do
    EXTRA=(); if test "$version" = old; then EXTRA=(-I"$OLD"); fi
    g++ -std=c++17 -O2 -ffunction-sections -fdata-sections "${EXTRA[@]}" "${INC[@]}" "$ROOT/tools/dsm_drain_liveness_test.cc" "$ROOT/framework/Log.cc" -Wl,--gc-sections -o "$OUT/drain-$version"
done
"$OUT/drain-new" > "$OUT/drain-new.log" 2>&1
set +e
"$OUT/drain-old" > "$OUT/drain-old.log" 2>&1
RC=$?
set -e
test "$RC" -eq 134
python3 -c 'from pathlib import Path; import sys; assert "UNBOUNDED_SAME_TICK_DRAIN" in Path(sys.argv[1]).read_text()' "$OUT/drain-old.log"
g++ -std=c++17 -O2 "${INC[@]}" "$ROOT/tools/pdes_idle_liveness_test.cc" "$ROOT/framework/Port.cc" "$ROOT/framework/Log.cc" -L"$ROOT/thirdparty/zeromq/lib" -lzmq -pthread -o "$OUT/idle"
"$OUT/idle" > "$OUT/idle.log" 2>&1
for name in atomic_liveness_reference_test atomic_rmw_reference_test outer_order_reference_test coherence_message_abi_test; do
    g++ -std=c++17 -O2 "${INC[@]}" "$ROOT/tools/$name.cc" -o "$OUT/$name"
    "$OUT/$name" > "$OUT/$name.log" 2>&1
done
bash "$ROOT/scripts/run_ru_combine_test.sh" > "$OUT/ru.log" 2>&1
printf '%s\n' "$OUT"
