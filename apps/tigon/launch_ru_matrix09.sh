#!/usr/bin/env bash
set -euo pipefail
base=/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113
test -d "$base/candidate09-inputs"
test -d "$base/matrix09-inputs"
slot=0
for spec in 2:1:64:0 2:1:128:0 2:2:32:0 2:2:32:1 4:1:32:0 4:1:32:1 8:1:32:0 8:1:32:1; do
    IFS=: read -r nodes sockets tx combine <<< "$spec"
    label=matrix09-${nodes}n${sockets}s-${tx}tx-on${combine}
    job=$base/jobs/$label
    test ! -e "$job"
    mkdir -p "$job"
    cp -al "$base/matrix09-inputs/." "$job/"
    first=$((256+slot*32));last=$((first+31))
    docker run -d --name p6-ru-$label --user 0:0 --cpuset-cpus="$first-$last" \
        -v "$job:/work" -w /work ubcc-dev:ubuntu20.04 \
        python3 apps/tigon/ru_gated_campaign.py --combine "$combine" \
        --candidate stage3-candidate-09 --cases "$nodes:$sockets:$tx"
    slot=$((slot+1))
done
