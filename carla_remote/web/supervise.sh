#!/usr/bin/env bash
# Runs the web viewer and relaunches it when needed. Used by ../start_web.sh;
# not meant to be run by hand.
#
# usage: supervise.sh LOGFILE PYTHON carla_web.py [options...]
#
#  - exit code 0   (normal stop, e.g. ../stop_web.sh)  -> done
#  - exit code 75  (the browser asked for another map)  -> relaunch on that map,
#                     keeping the chosen weather and camera (read from web/.restart)
#  - anything else (the CARLA client library can abort without a Python error)
#                  -> relaunch after 2 s; gives up after 4 crashes in a row
#                     that each happen within 30 s of starting
LOG="$1"; shift
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESTART_FILE="$HERE/.restart"
export CARLA_WEB_SUPERVISED=1
rm -f "$RESTART_FILE"
extra=()
fast_fails=0
while true; do
    start=$SECONDS
    "$@" "${extra[@]}" 2>&1 | tee -a "$LOG"
    rc=${PIPESTATUS[0]}
    if ((rc == 0)); then
        exit 0
    fi
    if ((rc == 75)); then
        if [[ -f "$RESTART_FILE" ]]; then read -r -a extra < "$RESTART_FILE"; rm -f "$RESTART_FILE"; fi
        fast_fails=0
        echo "[supervisor] relaunching on the requested map (${extra[*]}) ..." | tee -a "$LOG"
        continue
    fi
    if ((SECONDS - start < 30)); then fast_fails=$((fast_fails + 1)); else fast_fails=0; fi
    if ((fast_fails >= 4)); then
        echo "[supervisor] the viewer keeps crashing right after starting (exit $rc); giving up." | tee -a "$LOG"
        exit "$rc"
    fi
    echo "[supervisor] the viewer exited with code $rc; restarting in 2 s ..." | tee -a "$LOG"
    sleep 2
done
