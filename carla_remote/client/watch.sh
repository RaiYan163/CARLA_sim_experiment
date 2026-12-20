#!/usr/bin/env bash
# Run this on YOUR PC (Mac or Linux): opens the SSH tunnel to the CARLA web
# viewer on the server and opens the page in your browser. Nothing else is
# needed on your PC: no Python, no CARLA package.
#
#   ./watch.sh           open the tunnel + browser (viewer must be running on the server)
#   ./watch.sh start     start CARLA + viewer on the server first, then do the above
#   ./watch.sh stop      stop the viewer and CARLA on the server
#
# Ctrl-C closes the tunnel; the viewer keeps running on the server until "stop".
# Override without editing:  SERVER_HOST=100.80.179.112 ./watch.sh
set -euo pipefail

SERVER_USER="${SERVER_USER:-rashraf}"
SERVER_HOST="${SERVER_HOST:-131.123.237.31}"   # campus IP; Tailscale IP is 100.80.179.112
SERVER_SSH_PORT="${SERVER_SSH_PORT:-22}"
WEB_PORT="${WEB_PORT:-8765}"                   # must match WEB_PORT in config.env on the server
REMOTE_DIR="/mnt/sdb/raiyan_auto_cl/CARLA_sim_experiment/carla_remote"

SSH=(ssh -p "$SERVER_SSH_PORT" "$SERVER_USER@$SERVER_HOST")
URL="http://localhost:$WEB_PORT"

open_browser() {
    sleep 2
    if command -v open >/dev/null; then open "$URL"
    elif command -v xdg-open >/dev/null; then xdg-open "$URL" >/dev/null 2>&1 || true
    else echo "Open $URL in your browser."; fi
}

case "${1:-}" in
    stop)  "${SSH[@]}" "$REMOTE_DIR/stop_web.sh --all"; exit 0 ;;
    start) "${SSH[@]}" "$REMOTE_DIR/start_web.sh" ;;
    "")    ;;
    *)     echo "Use: ./watch.sh [start|stop]"; exit 1 ;;
esac

echo "Tunnel: $URL on this PC -> CARLA viewer on $SERVER_HOST. Ctrl-C closes it."
open_browser &
exec ssh -N -p "$SERVER_SSH_PORT" \
    -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
    -L "$WEB_PORT:127.0.0.1:$WEB_PORT" "$SERVER_USER@$SERVER_HOST"
