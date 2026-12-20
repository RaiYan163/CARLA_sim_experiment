#!/usr/bin/env bash
# Stop the CARLA server started by start_server.sh.
# Only stops the CARLA that uses the port in config.env, so other CARLA
# instances on this machine (on other ports) are left alone.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=config.env
source "$HERE/config.env"

PATTERN="CarlaUE4-Linux-Shipping .*-carla-rpc-port=${CARLA_RPC_PORT}( |\$)"
mapfile -t PIDS < <(pgrep -u "$(id -u)" -f -- "$PATTERN" || true)

if ((${#PIDS[@]} == 0)); then
    echo "No CARLA server running on port $CARLA_RPC_PORT."
else
    echo "Stopping CARLA (pid ${PIDS[*]}) ..."
    kill -INT "${PIDS[@]}" 2>/dev/null || true
    for _ in $(seq 1 15); do
        sleep 1
        alive=0
        for p in "${PIDS[@]}"; do kill -0 "$p" 2>/dev/null && alive=1; done
        ((alive == 0)) && break
    done
    for p in "${PIDS[@]}"; do
        if kill -0 "$p" 2>/dev/null; then
            echo "CARLA did not exit after 15s, forcing it (pid $p)."
            kill -KILL "$p" 2>/dev/null || true
        fi
    done
    echo "CARLA stopped."
fi

# The tmux session normally closes by itself once CARLA exits.
if tmux has-session -t "$TMUX_SESSION" 2>/dev/null; then
    sleep 1
    tmux kill-session -t "$TMUX_SESSION" 2>/dev/null || true
fi
