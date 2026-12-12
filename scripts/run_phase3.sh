#!/usr/bin/env bash
# Docker orchestration only on host. All build/tests/simulation run in Docker.
set -euo pipefail
ROOT="$(realpath "$(dirname "$0")/..")"
IMAGE=ubcc-dev:ubuntu20.04
IMAGE_ID="$(docker image inspect "$IMAGE" --format '{{.Id}}')"
exec docker run --rm --network none \
    -e "PHASE3_IMAGE_ID=$IMAGE_ID" \
    -v "$ROOT:$ROOT" -w "$ROOT" "$IMAGE" \
    python3 scripts/phase3_validate.py "$@"
