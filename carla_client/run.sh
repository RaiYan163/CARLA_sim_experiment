#!/usr/bin/env bash
# Run CARLA Python scripts on this Mac, inside a Linux container (Docker),
# against the CARLA server on the remote machine.
#
# 1. In one terminal, open the tunnel (keep it open):   ./tunnel.sh start
# 2. In another terminal, run your code:
#
#   ./run.sh test                    check the connection (incl. camera streaming)
#   ./run.sh scripts/hello.py        run a script from ./scripts (or any file in this folder)
#   ./run.sh shell                   interactive shell in the container
#   ./run.sh build                   (re)build the image, e.g. after editing requirements.txt
#
# Everything in this folder is mounted at /work in the container, so edit files
# on the Mac as usual. Extra arguments go to the script: ./run.sh scripts/x.py --foo 1
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

IMAGE=carla-client:0.9.16

if ! docker info >/dev/null 2>&1; then
    echo "Docker is not running. Start Docker Desktop and try again." >&2
    exit 1
fi

build() { docker build --platform linux/amd64 -t "$IMAGE" . ; }
docker image inspect "$IMAGE" >/dev/null 2>&1 || build

TTY=(); [[ -t 0 && -t 1 ]] && TTY=(-it)
run() {
    docker run --rm ${TTY[@]+"${TTY[@]}"} --platform linux/amd64 \
        -v "$PWD":/work \
        -e CARLA_HOST="${CARLA_HOST:-host.docker.internal}" \
        -e CARLA_PORT="${CARLA_PORT:-2000}" \
        "$IMAGE" "$@"
}

case "${1:-}" in
    "" | -h | --help) sed -n '2,14p' "${BASH_SOURCE[0]}" ;;
    build) build ;;
    shell) run bash ;;
    test)  shift; run python test_connection.py --host "${CARLA_HOST:-host.docker.internal}" --port "${CARLA_PORT:-2000}" "$@" ;;
    *)     run python "$@" ;;
esac
