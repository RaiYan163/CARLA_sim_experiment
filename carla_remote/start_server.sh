#!/usr/bin/env bash
# Start the CARLA simulator on this server, headless (no window), in a tmux
# session so it keeps running after you log out.
#
# Usage:  ./start_server.sh [extra CARLA flags]
#   e.g.  ./start_server.sh
#         ./start_server.sh -quality-level=Low
#
# Watch its output:  tmux attach -t carla_server   (detach again with Ctrl-b then d)
# Stop it:           ./stop_server.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=config.env
source "$HERE/config.env"

port_in_use() { ss -tln | awk '{print $4}' | grep -Eq "[:.]$1\$"; }

if tmux has-session -t "$TMUX_SESSION" 2>/dev/null; then
    echo "CARLA is already running (tmux session '$TMUX_SESSION')."
    echo "Check it with ./status.sh, or stop it with ./stop_server.sh"
    exit 0
fi

for p in "$CARLA_RPC_PORT" "$CARLA_STREAM_PORT"; do
    if port_in_use "$p"; then
        echo "ERROR: port $p is already in use on this server." >&2
        echo "Another CARLA (or another program) may be running. See: ss -tlnp | grep :$p" >&2
        echo "Or change CARLA_RPC_PORT / CARLA_STREAM_PORT in config.env." >&2
        exit 1
    fi
done

if [[ ! -x "$CARLA_ROOT/CarlaUE4.sh" ]]; then
    echo "ERROR: $CARLA_ROOT/CarlaUE4.sh not found. Fix CARLA_ROOT in config.env." >&2
    exit 1
fi

mkdir -p "$HERE/logs"
LOG="$HERE/logs/carla_$(date +%Y%m%d_%H%M%S).log"
ln -sfn "$LOG" "$HERE/logs/latest.log"

CMD=( "$CARLA_ROOT/CarlaUE4.sh"
      -RenderOffScreen            # headless: render on the GPU, no window
      -nosound
      "-carla-rpc-port=$CARLA_RPC_PORT"
      "-carla-streaming-port=$CARLA_STREAM_PORT"
      "-quality-level=$CARLA_QUALITY"
      "-graphicsadapter=$CARLA_GPU"
      "$@" )

echo "Starting CARLA (headless) on ports $CARLA_RPC_PORT/$CARLA_STREAM_PORT ..."
echo "Log: $LOG"
tmux new-session -d -s "$TMUX_SESSION" \
    "$(printf '%q ' "${CMD[@]}") 2>&1 | tee -a $(printf '%q' "$LOG")"

# Wait until CARLA opens its port (loading the first map takes a while).
for ((i = 0; i < START_TIMEOUT; i++)); do
    if port_in_use "$CARLA_RPC_PORT"; then
        echo "CARLA is up (took ${i}s). Clients can now connect to port $CARLA_RPC_PORT."
        exit 0
    fi
    if ! tmux has-session -t "$TMUX_SESSION" 2>/dev/null; then
        echo "ERROR: CARLA exited during startup. Last lines of the log:" >&2
        tail -n 30 "$LOG" >&2
        exit 1
    fi
    sleep 1
done

echo "WARNING: CARLA did not open port $CARLA_RPC_PORT within ${START_TIMEOUT}s." >&2
echo "It may still be loading. Check ./status.sh or: tail -f $HERE/logs/latest.log" >&2
exit 1
