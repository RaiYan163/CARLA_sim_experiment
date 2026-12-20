#!/usr/bin/env bash
# One-time setup on the server: create a conda environment with the CARLA
# Python package (from the wheel shipped with CARLA) and the example scripts'
# dependencies. Safe to run again; it skips what already exists.
#
# Usage:  ./setup_env.sh            CARLA + common example dependencies
#         ./setup_env.sh --full     also open3d (lidar viewer, ~500 MB)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=config.env
source "$HERE/config.env"

PYTAG="cp${CONDA_PYTHON_VERSION/./}"
WHEEL=$(ls "$CARLA_ROOT"/PythonAPI/carla/dist/carla-*-"$PYTAG"-*.whl 2>/dev/null | head -n1)
if [[ -z "$WHEEL" ]]; then
    echo "ERROR: no CARLA wheel for Python $CONDA_PYTHON_VERSION in $CARLA_ROOT/PythonAPI/carla/dist" >&2
    echo "Set CONDA_PYTHON_VERSION in config.env to 3.10, 3.11 or 3.12." >&2
    exit 1
fi

if conda env list | awk '{print $1}' | grep -qx "$CONDA_ENV"; then
    echo "conda env '$CONDA_ENV' already exists, reusing it."
else
    echo "Creating conda env '$CONDA_ENV' (Python $CONDA_PYTHON_VERSION) ..."
    conda create -y -n "$CONDA_ENV" -c conda-forge --override-channels "python=$CONDA_PYTHON_VERSION" pip
fi

PIP=(conda run --no-capture-output -n "$CONDA_ENV" python -m pip install --upgrade)
echo "Installing $(basename "$WHEEL") ..."
"${PIP[@]}" "$WHEEL"
echo "Installing example dependencies ..."
"${PIP[@]}" "numpy<2.0.0" pygame matplotlib Pillow networkx shapely future
if [[ "${1:-}" == "--full" ]]; then
    "${PIP[@]}" open3d
fi

conda run -n "$CONDA_ENV" python -c "import carla; print('carla Python package OK:', carla.Client('127.0.0.1', 1).get_client_version())"
echo
echo "Done. Use it with:  conda activate $CONDA_ENV"
