#!/usr/bin/env bash
set -euo pipefail
test -f /.dockerenv || { printf '%s\n' 'ERROR(tooling): Docker required' >&2; exit 2; }
mkdir -p build
g++ -std=c++17 -O3 -DNDEBUG -Wall -Wextra tools/streaming_order_checker.cc \
  -Wl,-l:libzstd.so.1 -Wl,-l:libsqlite3.so.0 -Wl,-l:libcrypto.so.1.1 \
  -o build/streaming_order_checker
