#!/usr/bin/env bash
# You (Girish) — run AFTER daily kubeconfig setup.
# Starts local ConMan API + free Cloudflare quick tunnel.
# Junior uses the fixed GitHub Pages UI; this script prints the share link
# with ?api=<tunnel> so she does not configure anything.
set -euo pipefail
cd "$(dirname "$0")"

export CONMAN_UI_HOST="${CONMAN_UI_HOST:-127.0.0.1}"
export CONMAN_UI_PORT="${CONMAN_UI_PORT:-8765}"
export CONMAN_CORS="${CONMAN_CORS:-*}"

PAGES_URL="${CONMAN_PAGES_URL:-https://girish2810.github.io/conman-ui/}"

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "cloudflared not found. Install: brew install cloudflare/cloudflare/cloudflared" >&2
  exit 1
fi
if ! command -v kubectl >/dev/null 2>&1; then
  echo "kubectl not found — run setup-kubeconfig-amaginow3-production-silver-cluster.sh first" >&2
  exit 1
fi
if ! kubectl get ns polaris >/dev/null 2>&1; then
  echo "WARN: cannot reach namespace polaris — did you run the kubeconfig setup today?" >&2
fi

LOG="$(mktemp -t conman-tunnel.XXXXXX.log)"
cleanup() {
  [[ -n "${API_PID:-}" ]] && kill "$API_PID" 2>/dev/null || true
  [[ -n "${TUNNEL_PID:-}" ]] && kill "$TUNNEL_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> starting local API on http://${CONMAN_UI_HOST}:${CONMAN_UI_PORT}"
python3 server.py &
API_PID=$!
sleep 1

echo "==> starting free Cloudflare quick tunnel"
cloudflared tunnel --url "http://${CONMAN_UI_HOST}:${CONMAN_UI_PORT}" --no-autoupdate >"$LOG" 2>&1 &
TUNNEL_PID=$!

API_PUBLIC=""
for _ in $(seq 1 40); do
  API_PUBLIC="$(grep -Eo 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG" | head -1 || true)"
  if [[ -n "$API_PUBLIC" ]]; then
    break
  fi
  sleep 0.5
done

if [[ -z "$API_PUBLIC" ]]; then
  echo "tunnel URL not found yet; last log:" >&2
  tail -40 "$LOG" >&2 || true
  exit 1
fi

SHARE="${PAGES_URL}?api=$(python3 -c 'import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1], safe=""))' "$API_PUBLIC")"

echo
echo "============================================================"
echo "  Junior opens this link (bookmark OK after first open):"
echo
echo "  $SHARE"
echo
echo "  API tunnel (also works as all-in-one UI): $API_PUBLIC"
echo "  Keep this terminal open while she works."
echo "============================================================"
echo

wait
