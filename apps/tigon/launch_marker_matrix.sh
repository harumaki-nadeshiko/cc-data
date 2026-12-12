#!/usr/bin/env bash
set -euo pipefail
base=/mnt/data-xfs/cgc/cc-ep-remote/p6-markers-20261113
while read -r label nodes sockets tx cpus; do
    job="$base/jobs/$label"
    test ! -e "$job"
    mkdir -p "$job/build/tigon/stability-study" "$job/build/bin"
    cp -al "$base/inputs/apps" "$base/inputs/configs" "$base/inputs/gem5" "$job/"
    cp -al "$base/inputs/build/bin/." "$job/build/bin/"
    cp -al "$base/inputs/build/tigon/stability-study/." "$job/build/tigon/stability-study/"
    cp -al "$base/inputs/build/tigon/bench_ycsb.elf" "$job/build/tigon/"
    docker run -d --name "p6-markers-$label" --user 0:0 --cpuset-cpus="$cpus" \
        -v "$job:/work" -w /work ubcc-dev:ubuntu20.04 \
        python3 apps/tigon/marker_campaign.py --label "$label" \
        --nodes "$nodes" --sockets "$sockets" --transactions "$tx"
done <<'MATRIX'
2n1s-64tx 2 1 64 16-31
2n1s-128tx 2 1 128 32-47
4n1s-32tx 4 1 32 48-71
8n1s-32tx 8 1 32 72-103
2n2s-32tx 2 2 32 104-127
MATRIX
