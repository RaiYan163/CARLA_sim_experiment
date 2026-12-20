#!/usr/bin/env python3
"""Check that a CARLA server is reachable and that sensor data streams back.

Run it on your PC (with the SSH tunnel open) or on the server itself:
    python test_connection.py                  # connects to 127.0.0.1:2000
    python test_connection.py --port 2000 --timeout 30

It checks three things:
  1. the RPC port (2000) answers         -> commands reach CARLA
  2. the world and map can be read
  3. a small camera sends one image      -> the streaming port (2001) works too
It spawns one camera for the test and removes it afterwards.
"""
import argparse
import queue
import sys

try:
    import carla
except ImportError:
    sys.exit(
        "The 'carla' Python package is not installed in this Python.\n"
        "Install it with:  pip install carla==0.9.16   (needs Python 3.10, 3.11 or 3.12)"
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="CARLA host (default 127.0.0.1, i.e. through the tunnel)")
    ap.add_argument("--port", type=int, default=2000, help="CARLA RPC port (default 2000)")
    ap.add_argument("--timeout", type=float, default=20.0, help="seconds to wait for each step (default 20)")
    ap.add_argument("--no-sensor", action="store_true", help="skip the camera test (step 3)")
    args = ap.parse_args()

    client = carla.Client(args.host, args.port)
    client.set_timeout(args.timeout)

    print(f"[1/3] Connecting to CARLA at {args.host}:{args.port} ...")
    try:
        server_version = client.get_server_version()
    except RuntimeError as err:
        print(f"FAIL  could not reach the CARLA server: {err}")
        print("      - Is the server running?  On the server:  ./status.sh")
        print(f"      - Is the SSH tunnel open, forwarding ports {args.port} AND {args.port + 1}?")
        return 1
    client_version = client.get_client_version()
    print(f"      OK  server {server_version}, client {client_version}")
    if server_version != client_version:
        print("      WARNING  versions differ; install carla==" + server_version + " on this machine.")

    world = client.get_world()
    print(f"[2/3] OK  map: {world.get_map().name}, actors in the world: {len(world.get_actors())}")

    if args.no_sensor:
        print("PASS (camera test skipped)")
        return 0

    print(f"[3/3] Spawning a test camera to check the streaming port ({args.port + 1}) ...")
    bp = world.get_blueprint_library().find("sensor.camera.rgb")
    bp.set_attribute("image_size_x", "320")
    bp.set_attribute("image_size_y", "240")
    spawn_points = world.get_map().get_spawn_points()
    where = spawn_points[0] if spawn_points else carla.Transform()
    where.location.z += 2.0
    camera = world.spawn_actor(bp, where)
    images = queue.Queue()
    camera.listen(images.put)
    try:
        if world.get_settings().synchronous_mode:
            # Someone set the world to synchronous mode: it only advances when a client ticks it.
            world.tick()
        image = images.get(timeout=args.timeout)
        print(f"      OK  received a {image.width}x{image.height} image (frame {image.frame})")
    except queue.Empty:
        print(f"FAIL  no image arrived within {args.timeout:.0f}s.")
        print(f"      Commands work but sensor data does not: forward port {args.port + 1} through the tunnel too,")
        print(f"      using the same number on both ends (-L {args.port + 1}:127.0.0.1:{args.port + 1}).")
        return 1
    finally:
        camera.stop()
        camera.destroy()

    print("PASS  CARLA is reachable and sensor data streams back.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
