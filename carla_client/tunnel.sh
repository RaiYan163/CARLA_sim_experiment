#!/usr/bin/env bash
# Run this on YOUR PC (Linux, or macOS for the tunnel only), not on the server.
#
#   ./tunnel.sh           open the tunnel (CARLA must already be running on the server)
#   ./tunnel.sh start     start CARLA on the server, then open the tunnel
#   ./tunnel.sh stop      stop CARLA on the server
#   ./tunnel.sh status    show the server's CARLA status
#   ./tunnel.sh fetch     copy CARLA's example scripts from the server into ./PythonAPI
#
# Keep the terminal open while you use CARLA; Ctrl-C closes the tunnel
# (CARLA keeps running on the server until you run "./tunnel.sh stop").
#
# Override the defaults without editing:  SERVER_HOST=100.80.179.112 ./tunnel.sh
set -euo pipefail

SERVER_USER="${SERVER_USER:-rashraf}"
SERVER_HOST="${SERVER_HOST:-131.123.237.31}"   # campus IP; Tailscale IP is 100.80.179.112
SERVER_SSH_PORT="${SERVER_SSH_PORT:-22}"
REMOTE_DIR="/mnt/sdb/raiyan_auto_cl/CARLA_sim_experiment/carla_remote"
CARLA_ROOT="/mnt/sdb/raiyan_auto_cl/v0916"

# Must match config.env on the server. The streaming port must have the SAME
# number on your PC as on the server: CARLA tells the client which port to use.
RPC_PORT=2000
STREAM_PORT=2001

SSH=(ssh -p "$SERVER_SSH_PORT" "$SERVER_USER@$SERVER_HOST")

open_tunnel() {
    echo "Opening tunnel: localhost:$RPC_PORT and :$STREAM_PORT on this PC -> CARLA on $SERVER_HOST"
    echo "Connect your scripts to host 127.0.0.1, port $RPC_PORT. Press Ctrl-C to close the tunnel."
    exec ssh -N -p "$SERVER_SSH_PORT" \
        -o ExitOnForwardFailure=yes \
        -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
        -L "$RPC_PORT:127.0.0.1:$RPC_PORT" \
        -L "$STREAM_PORT:127.0.0.1:$STREAM_PORT" \
        "$SERVER_USER@$SERVER_HOST"
}

case "${1:-}" in
    "")     open_tunnel ;;
    start)  "${SSH[@]}" "$REMOTE_DIR/start_server.sh" && open_tunnel ;;
    stop)   "${SSH[@]}" "$REMOTE_DIR/stop_server.sh" ;;
    status) "${SSH[@]}" "$REMOTE_DIR/status.sh" ;;
    fetch)
        mkdir -p PythonAPI
        scp -P "$SERVER_SSH_PORT" -r \
            "$SERVER_USER@$SERVER_HOST:$CARLA_ROOT/PythonAPI/examples" \
            "$SERVER_USER@$SERVER_HOST:$CARLA_ROOT/PythonAPI/carla" \
            PythonAPI/
        rm -rf PythonAPI/carla/dist   # server-side wheels, not needed here
        echo "Examples copied to ./PythonAPI/examples (they find ./PythonAPI/carla/agents by themselves)."
        ;;
    *) echo "Unknown command '$1'. Use: start | stop | status | fetch | (nothing)"; exit 1 ;;
esac
