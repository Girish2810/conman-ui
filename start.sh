#!/usr/bin/env bash
# Local ConMan UI — share this folder; no cluster deploy.
set -euo pipefail
cd "$(dirname "$0")"
export CONMAN_UI_HOST="${CONMAN_UI_HOST:-127.0.0.1}"
export CONMAN_UI_PORT="${CONMAN_UI_PORT:-8765}"

# Optional: pin kube context
# export KUBE_CONTEXT='nandi@an3-production-silver'

echo "Starting ConMan UI on http://${CONMAN_UI_HOST}:${CONMAN_UI_PORT}"
exec python3 server.py
