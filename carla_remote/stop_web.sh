#!/usr/bin/env bash
# Stop the browser viewer; it removes the cars it created first.
#
# Usage:  ./stop_web.sh          stop the viewer only (CARLA keeps running)
#         ./stop_web.sh --all    stop the viewer and CARLA
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=config.env
source "$HERE/config.env"

# anchored on the python process, so the supervisor script (a "bash ..." process) is not matched
PATTERN="^[^ ]*python[^ ]* -u [^ ]*web/carla_web.py .*--web-port ${WEB_PORT}( |\$)"
mapfile -t PIDS < <(pgrep -u "$(id -u)" -f -- "$PATTERN" || true)

if ((${#PIDS[@]} == 0)); then
    echo "The web viewer is not running."
else
    echo "Stopping the web viewer (pid ${PIDS[*]}) ..."
    kill -INT "${PIDS[@]}" 2>/dev/null || true
    for _ in $(seq 1 15); do
        sleep 1
        alive=0
        for p in "${PIDS[@]}"; do kill -0 "$p" 2>/dev/null && alive=1; done
        ((alive == 0)) && break
    done
    for p in "${PIDS[@]}"; do
        kill -0 "$p" 2>/dev/null && { echo "Forcing pid $p."; kill -KILL "$p" 2>/dev/null || true; }
    done
    echo "Web viewer stopped."
fi
tmux has-session -t "$WEB_SESSION" 2>/dev/null && { sleep 1; tmux kill-session -t "$WEB_SESSION" 2>/dev/null || true; }

if [[ "${1:-}" == "--all" ]]; then
    "$HERE/stop_server.sh"
fi
