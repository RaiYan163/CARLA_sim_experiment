#!/usr/bin/env python3
"""Smallest useful CARLA client script: connect, print what's in the world.

    ./run.sh scripts/hello.py

CARLA_HOST / CARLA_PORT come from the container environment (set by run.sh).
Copy this file as a starting point for your own experiments.
"""
import os

import carla

host = os.environ.get("CARLA_HOST", "127.0.0.1")
port = int(os.environ.get("CARLA_PORT", "2000"))

client = carla.Client(host, port)
client.set_timeout(20.0)
world = client.get_world()

print(f"server {client.get_server_version()} / client {client.get_client_version()}")
print("map:", world.get_map().name)
print("weather:", world.get_weather())
actors = world.get_actors()
print("actors:", len(actors), "| vehicles:", len(actors.filter("vehicle.*")))
