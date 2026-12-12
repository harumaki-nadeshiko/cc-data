#!/bin/bash
# Unified-build entry point. Never bootstrap or execute models on the host.
# Outputs live under build/m1 so the standard remote artifact sync includes them.
set -euo pipefail

if [[ ! -f /.dockerenv ]]; then
    echo 'phase1 herd gate requires Docker image ubcc-dev:ubuntu20.04' >&2
    exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
GATE="$ROOT/scripts/phase1_herd_gate.py"
CACHE="$ROOT/build/m1/herdtools7"
OUTPUT="$ROOT/build/m1/litmus"
LITMUS="$ROOT/tests/e2e/litmus"
JOBS="${PHASE1_HERD_JOBS:-8}"
TIMEOUT="${PHASE1_HERD_TIMEOUT:-120}"
MODE=gate

usage() {
    echo 'Usage: bash scripts/phase1_herd_gate.sh [--bootstrap-only|--verify-only]'
    echo '       [--output DIR] [--cache DIR] [--litmus-dir DIR] [--jobs 8..16] [--timeout SECONDS]'
    echo 'Default: bootstrap pinned official herd7, enumerate all 32 programs, freeze evidence.'
    echo '--verify-only: check frozen receipt and artifact hashes; no build, git, opam or model execution.'
}
while [[ $# -gt 0 ]]; do
    case "$1" in
        --bootstrap-only) MODE=bootstrap; shift ;;
        --verify-only) MODE=verify; shift ;;
        --output|--cache|--litmus-dir|--jobs|--timeout)
            [[ $# -ge 2 && -n "$2" ]] || { usage >&2; exit 2; }
            case "$1" in
                --output) OUTPUT="$2" ;;
                --cache) CACHE="$2" ;;
                --litmus-dir) LITMUS="$2" ;;
                --jobs) JOBS="$2" ;;
                --timeout) TIMEOUT="$2" ;;
            esac
            shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done
[[ "$JOBS" =~ ^[0-9]+$ ]] && (( JOBS >= 8 && JOBS <= 16 )) || {
    echo 'herd build jobs must be between 8 and 16 (default 8)' >&2; exit 2;
}
[[ "$TIMEOUT" =~ ^[0-9]+$ ]] && (( TIMEOUT > 0 )) || {
    echo 'model timeout must be a positive number of seconds' >&2; exit 2;
}

if [[ "$MODE" == verify ]]; then
    exec "$PYTHON" "$GATE" verify-receipt --output "$OUTPUT" --litmus-dir "$LITMUS"
fi

# Invalidate an earlier PASS before ANY network/bootstrap operation can fail.
if [[ "$MODE" == gate ]]; then
    "$PYTHON" "$GATE" begin --output "$OUTPUT"
fi
mkdir -p "$CACHE"
CACHE="$(cd "$CACHE" && pwd)"
exec 9>"$CACHE/bootstrap.lock"
flock -n 9 || { echo 'Another herd bootstrap/gate owns this cache' >&2; exit 2; }
SOURCE="$CACHE/source"
HERD="$CACHE/install/bin/herd7"
BOOTSTRAP="$CACHE/bootstrap.json"

if [[ -f "$BOOTSTRAP" ]]; then
    # An inconsistent frozen cache is an error, never an implicit repair epoch.
    "$PYTHON" "$GATE" check-bootstrap --source "$SOURCE" --herd "$HERD" --bootstrap "$BOOTSTRAP"
else
    exec > >(tee -a "$CACHE/bootstrap.log") 2>&1
    export DEBIAN_FRONTEND=noninteractive
    export OPAMROOT="$CACHE/opam-root"
    export OPAMYES=1 OPAMJOBS="$JOBS" DUNEJOBS="$JOBS" MAKEFLAGS="-j$JOBS"
    export OPAMROOTISOK=1 OPAMCONFIRMLEVEL=unsafe-yes OPAMCLI=2.0
    export OPAMRETRIES=5 OPAMDOWNLOADJOBS=4 OPAMREQUIRECHECKSUMS=1
    # These are package pins, not a claim that apt's OS dependency graph is pinned.
    # The full resolved opam and apt inventories are saved in bootstrap provenance.
    if [[ "$(id -u)" == 0 ]]; then
        APT=(apt-get)
    elif command -v sudo >/dev/null && sudo -n true; then
        APT=(sudo -n apt-get)
    else
        echo 'Bootstrap needs root (or passwordless sudo) inside the Docker build epoch' >&2
        exit 2
    fi
    "${APT[@]}" -o Acquire::Retries=3 update
    "${APT[@]}" -o Acquire::Retries=3 install -y --no-install-recommends \
        build-essential opam m4 pkg-config libgmp-dev ca-certificates git curl \
        rsync unzip bubblewrap util-linux debianutils
    # Archive-first avoids the known Git smart-HTTP GnuTLS failure. Both
    # transports prove the SAME commit/tree; no alternate model/version exists.
    "$PYTHON" "$GATE" fetch-source --source "$SOURCE"
    if [[ ! -f "$OPAMROOT/config" ]]; then
        opam init --bare --disable-sandboxing --no-setup -y default https://opam.ocaml.org
    fi
    SWITCH="$CACHE/switch"
    # One authoritative pin table supplies every install request, including
    # menhirLib/Sdk/CST and ocamlfind; the solver cannot silently upgrade them.
    "$PYTHON" "$GATE" package-pins > "$CACHE/package-requests.txt"
    mapfile -t OPAM_PACKAGES < "$CACHE/package-requests.txt"
    [[ ${#OPAM_PACKAGES[@]} -eq 10 ]] || { echo 'Incomplete opam pin requests' >&2; exit 2; }
    # Resolve every named version BEFORE the compiler build starts. Missing
    # repository package metadata is a hard error, never a relaxed constraint.
    for package in "${OPAM_PACKAGES[@]}"; do
        opam show --field=version "$package" >/dev/null
    done
    if [[ ! -d "$SWITCH/_opam" ]]; then
        opam switch create "$SWITCH" ocaml-base-compiler.4.14.2 --jobs="$JOBS" -y
    fi
    opam install --switch="$SWITCH" --jobs="$JOBS" -y "${OPAM_PACKAGES[@]}"
    # Build only the official herd executable, not the entire tool/test suite.
    # An exported archive has no .git. Generate the upstream Version.ml template
    # from the proven pin, never from the enclosing cc-ep checkout's Git HEAD.
    "$PYTHON" "$GATE" prepare-build --source "$SOURCE" --prefix "$CACHE/install"
    opam exec --switch="$SWITCH" -- dune build --root "$SOURCE" \
        --profile release -j "$JOBS" herd/herd.exe
    mkdir -p "$CACHE/install/bin"
    install -m 0755 "$SOURCE/_build/default/herd/herd.exe" "$HERD"
    opam list --switch="$SWITCH" --installed --columns=name,installed-version --short \
        > "$CACHE/opam-packages.txt"
    opam switch export --switch="$SWITCH" "$CACHE/opam-switch.export"
    dpkg-query -W > "$CACHE/apt-packages.txt"
    "$PYTHON" "$GATE" record-bootstrap --source "$SOURCE" --herd "$HERD" \
        --bootstrap "$BOOTSTRAP" --jobs "$JOBS"
fi

if [[ "$MODE" == bootstrap ]]; then
    echo "Pinned herd7 bootstrap ready: $HERD"
    exit 0
fi
exec "$PYTHON" "$GATE" gate --source "$SOURCE" --herd "$HERD" \
    --bootstrap "$BOOTSTRAP" --litmus-dir "$LITMUS" --output "$OUTPUT" --timeout "$TIMEOUT"
