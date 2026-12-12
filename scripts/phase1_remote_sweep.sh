#!/usr/bin/env bash
# Host orchestration only: every executable test/simulation stays in Docker.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE="${PHASE1_REMOTE:-cgc@10.129.163.38}"
REMOTE_ROOT="${PHASE1_REMOTE_ROOT:-/mnt/data-xfs/cgc/cc-ep-remote/se-phase1}"
KEY="${PHASE1_SSH_KEY:-/mnt/data2/cgc/.ssh/id_rsa_np}"
EPOCH="${PHASE1_EPOCH:-phase1-wrapup-$(date +%Y%m%d-%H%M%S)}"
IMAGE="ubcc-dev:ubuntu20.04"
SSH=(ssh -i "$KEY" -o BatchMode=yes)
RSH="ssh -i $KEY -o BatchMode=yes"
MODE="${1:---launch}"
case "$MODE" in --sync-only|--launch|--status) ;; *) echo "Usage: $0 [--sync-only|--launch|--status]" >&2; exit 2 ;; esac
[[ "$EPOCH" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo 'Invalid epoch name' >&2; exit 2; }
[[ "$REMOTE_ROOT" == /mnt/data-xfs/cgc/* && "$REMOTE_ROOT" != *" "* ]] || { echo 'Invalid remote workspace' >&2; exit 2; }

if [ "$MODE" = --status ]; then
    "${SSH[@]}" "$REMOTE" "docker inspect '$EPOCH' --format '{{json .State}}'; docker logs --tail 40 '$EPOCH'"
    exit
fi
test -f "$ROOT/build/m1/epoch.json" || {
    echo 'Missing unified Phase1 build receipt build/m1/epoch.json; no automatic build or old-binary fallback.' >&2
    exit 2
}
for file in build/ARM/gem5.opt build/bin/ubio build/bin/networksim build/bin/barrier_manager; do
    test -x "$ROOT/$file" || { echo "Missing artifact: $file" >&2; exit 2; }
done
"${SSH[@]}" "$REMOTE" "test -d '$REMOTE_ROOT'; docker image inspect '$IMAGE' --format '{{.Id}}'; nproc; free -g; df -h '$REMOTE_ROOT'"
for dir in config configs framework modules protocol scripts tests tools thirdparty include; do
    [ -d "$ROOT/$dir" ] || continue
    rsync -a --delete --exclude='.git' --exclude='__pycache__' --exclude='*.pyc' \
        -e "$RSH" "$ROOT/$dir/" "$REMOTE:$REMOTE_ROOT/$dir/"
done
rsync -a --delete --exclude='.git' --exclude='build' --exclude='shared_ipc' \
    --exclude='__pycache__' --exclude='*.pyc' -e "$RSH" "$ROOT/gem5/" "$REMOTE:$REMOTE_ROOT/gem5/"
rsync -a -e "$RSH" "$ROOT/AGENTS.md" "$ROOT/.gitmodules" "$REMOTE:$REMOTE_ROOT/"
rsync -a --delete -e "$RSH" "$ROOT/build/bin/" "$REMOTE:$REMOTE_ROOT/build/bin/"
rsync -a --delete -e "$RSH" "$ROOT/build/framework/" "$REMOTE:$REMOTE_ROOT/build/framework/"
rsync -a --delete -e "$RSH" "$ROOT/build/m1/" "$REMOTE:$REMOTE_ROOT/build/m1/"
rsync -a -e "$RSH" "$ROOT/build/ARM/gem5.opt" "$REMOTE:$REMOTE_ROOT/build/ARM/gem5.opt"
if [ "$MODE" = --sync-only ]; then exit; fi

# A single shared pool: jobs is only a ceiling, never a replacement for weights.
# One container confines the campaign; no host Python, compiler, or simulator.
"${SSH[@]}" "$REMOTE" "docker run -d --name '$EPOCH' --cpus=384 --memory=875g --memory-swap=875g --shm-size=8g --user \$(id -u):\$(id -g) -e HOME=/tmp -v '$REMOTE_ROOT:$REMOTE_ROOT' -v '$REMOTE_ROOT/build/ARM/gem5.opt:$REMOTE_ROOT/build/ARM/gem5.opt:ro' -v '$REMOTE_ROOT/build/bin:$REMOTE_ROOT/build/bin:ro' -v '$REMOTE_ROOT/build/m1:$REMOTE_ROOT/build/m1:ro' -w '$REMOTE_ROOT' '$IMAGE' python3 scripts/phase1_resource_monitor.py --output 'logs/$EPOCH' -- python3 scripts/run_phase1_wrapup_matrix.py --output 'logs/$EPOCH' --slots 384 --ram-gib 700 --jobs 76"
echo "REMOTE_OUTPUT=$REMOTE_ROOT/logs/$EPOCH"
echo "REMOTE_CONTAINER=$EPOCH"
