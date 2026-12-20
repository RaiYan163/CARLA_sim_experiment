#!/usr/bin/env bash
# Show whether the CARLA server is running, which ports it listens on,
# its GPU memory, and the end of its log.
#
# Usage:  ./status.sh          quick status
#         ./status.sh --test   also connect to it and check a camera works
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=config.env
source "$HERE/config.env"

PATTERN="CarlaUE4-Linux-Shipping .*-carla-rpc-port=${CARLA_RPC_PORT}( |\$)"
PIDS=$(pgrep -u "$(id -u)" -f -- "$PATTERN" | tr '\n' ' ')

echo "== Process =="
if [[ -n "$PIDS" ]]; then
    echo "RUNNING  pid $PIDS (tmux session '$TMUX_SESSION')"
    ps -o pid,etime,%cpu,rss -p ${PIDS} | sed 's/^/  /'
else
    echo "NOT RUNNING. Start it with ./start_server.sh"
fi

echo "== Ports =="
for p in "$CARLA_RPC_PORT" "$CARLA_STREAM_PORT"; do
    if ss -tln | awk '{print $4}' | grep -Eq "[:.]$p\$"; then
        echo "  $p listening"
    else
        echo "  $p not listening"
    fi
done

echo "== Web viewer =="
if pgrep -u "$(id -u)" -f -- "web/carla_web.py" >/dev/null; then
    echo "  RUNNING on port ${WEB_PORT} (tmux session '$WEB_SESSION'); start/stop: ./start_web.sh, ./stop_web.sh"
else
    echo "  not running. Start it with ./start_web.sh"
fi

echo "== GPU =="
nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total --format=csv,noheader 2>/dev/null | sed 's/^/  /'
nvidia-smi 2>/dev/null | grep -i carla | sed 's/^/  /'

if [[ -e "$HERE/logs/latest.log" ]]; then
    echo "== Last log lines ($HERE/logs/latest.log) =="
    tail -n 8 "$HERE/logs/latest.log" | sed 's/^/  /'
fi

if [[ "${1:-}" == "--test" ]]; then
    echo "== Connection test =="
    conda run --no-capture-output -n "$CONDA_ENV" \
        python "$HERE/client/test_connection.py" --host 127.0.0.1 --port "$CARLA_RPC_PORT"
fi
