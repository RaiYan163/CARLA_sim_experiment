#!/usr/bin/env bash
# Start the browser viewer for CARLA on this server (and CARLA itself if it
# isn't running yet). It keeps running in a tmux session after you log out.
#
# Usage:  ./start_web.sh [extra carla_web.py options]
#   e.g.  ./start_web.sh --map Town03 --traffic 40
#         ./start_web.sh --width 1280 --height 720 --quality 80
#
# Then, on your PC, open the tunnel and the page (see README.md):
#   ssh -N -L 8765:127.0.0.1:8765 rashraf@<server>     ->  http://localhost:8765
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=config.env
source "$HERE/config.env"

port_in_use() { ss -tln | awk '{print $4}' | grep -Eq "[:.]$1\$"; }

if tmux has-session -t "$WEB_SESSION" 2>/dev/null; then
    echo "The web viewer is already running (tmux session '$WEB_SESSION'). Stop it with ./stop_web.sh"
    exit 0
fi
if port_in_use "$WEB_PORT"; then
    echo "ERROR: port $WEB_PORT is already in use on this server (not by this viewer)." >&2
    echo "Change WEB_PORT in config.env (and the port in your tunnel command)." >&2
    exit 1
fi

CONDA_BASE="$(conda info --base 2>/dev/null || echo "$HOME/miniconda3")"
PY="$CONDA_BASE/envs/$CONDA_ENV/bin/python"
if [[ ! -x "$PY" ]]; then
    echo "ERROR: conda env '$CONDA_ENV' not found. Run ./setup_env.sh first." >&2
    exit 1
fi

if ! port_in_use "$CARLA_RPC_PORT"; then
    "$HERE/start_server.sh"
fi

mkdir -p "$HERE/logs"
LOG="$HERE/logs/web_$(date +%Y%m%d_%H%M%S).log"
ln -sfn "$LOG" "$HERE/logs/web_latest.log"

CMD=( "$PY" -u "$HERE/web/carla_web.py"
      --port "$CARLA_RPC_PORT" --web-port "$WEB_PORT"
      --width "$WEB_WIDTH" --height "$WEB_HEIGHT" --fps "$WEB_FPS"
      --quality "$WEB_QUALITY" --traffic "$WEB_TRAFFIC"
      "$@" )

echo "Starting the web viewer ..."
tmux new-session -d -s "$WEB_SESSION" "$(printf '%q ' "$HERE/web/supervise.sh" "$LOG" "${CMD[@]}")"

for ((i = 0; i < 90; i++)); do
    if curl -fs "http://127.0.0.1:$WEB_PORT/state" 2>/dev/null | grep -q '"loading": false'; then
        echo "Ready (took ${i}s). Log: $LOG"
        echo
        echo "On your PC, open the tunnel and then the page:"
        echo "  ssh -N -L $WEB_PORT:127.0.0.1:$WEB_PORT $USER@<this server's address>"
        echo "  http://localhost:$WEB_PORT"
        exit 0
    fi
    if ! tmux has-session -t "$WEB_SESSION" 2>/dev/null; then
        echo "ERROR: the web viewer exited. Last lines of the log:" >&2
        tail -n 20 "$LOG" >&2
        exit 1
    fi
    sleep 1
done
echo "WARNING: the viewer did not become ready in 90s. See: tail -f $HERE/logs/web_latest.log" >&2
exit 1
