#!/usr/bin/env bash
# Usage : benchmarks/run-bench.sh profiles/<famille>/<profil>.yaml [--models-dir DIR] [--attach URL]
set -eu
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}"
exec "${PYTHON:-python3}" -m bench run "$@"
