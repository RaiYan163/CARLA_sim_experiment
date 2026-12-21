# CARLA Python client for Apple Silicon Macs.
#
# The `carla` pip package has no macOS build, but it does have a Linux x86_64
# one. This image runs that Linux client under emulation. It needs no GPU:
# the simulator itself runs on the server, and this container only talks to it
# through the SSH tunnel (see tunnel.sh).
FROM python:3.10-slim

WORKDIR /work
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Reach the SSH tunnel that listens on the Mac's localhost.
ENV CARLA_HOST=host.docker.internal \
    CARLA_PORT=2000 \
    PYTHONUNBUFFERED=1
