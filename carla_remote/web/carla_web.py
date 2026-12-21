#!/usr/bin/env python3
"""Watch and drive CARLA from a web browser, with a live dashboard.

Runs on the SERVER next to CARLA. It connects to CARLA, spawns a car (plus some
traffic) and a camera, and serves a web page (dashboard.html) that shows the
camera as live video next to the car's status and a minimap. The keyboard
drives the car; the mouse looks around. Open the page on your PC through an
SSH tunnel (see ../README.md).

    python carla_web.py                      # defaults: CARLA 127.0.0.1:2000, web port 8765
    python carla_web.py --traffic 40 --width 1280 --height 720

The web server listens on 127.0.0.1 only, so it is reachable through the SSH
tunnel and nowhere else. Stop it with Ctrl-C: it removes the cars it created.
"""
import argparse
import io
import json
import math
import os
import queue
import random
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
from PIL import Image

try:
    import carla
except ImportError:
    sys.exit("The 'carla' package is missing. Run this inside the conda env:  conda activate carla")

HERE = os.path.dirname(os.path.abspath(__file__))

# Camera presets. An "orbit" camera circles the car (yaw / pitch above the horizon / distance).
# A "look" camera sits at the driver's seat and turns on the spot (yaw / pitch).
VIEWS = {
    "chase": {"mode": "orbit", "yaw": 0.0, "pitch": 14.0, "dist": 6.5, "fov": 90},
    "hood": {"mode": "look", "yaw": 0.0, "pitch": 0.0, "dist": 0.0, "fov": 100},
    "top": {"mode": "orbit", "yaw": 0.0, "pitch": 90.0, "dist": 28.0, "fov": 90},
}
EGO_BLUEPRINT = "vehicle.tesla.model3"
RESTART_EXIT_CODE = 75  # tells supervise.sh to relaunch me on another map
RESTART_FILE = os.path.join(HERE, ".restart")
CONTROL_TIMEOUT = 2.0  # seconds without browser input before the car brakes
NEARBY_METERS = 30.0  # "nearby cars" radius on the dashboard
ROAD_SPACING = 2.5  # meters between lane-centre points sent for the minimap


def short_map(name):
    return name.split("/")[-1]


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


STOP_SPEED = 0.5  # m/s: slower than this counts as stopped
REVERSE_THROTTLE = 0.7


def drive_inputs(throttle, brake, reverse_gear, fwd_speed):
    """Turn the pressed keys into (throttle, brake, reverse) like a car game does.

    W drives forward, S brakes while the car rolls forward and, once it has stopped,
    drives backwards. Pressing the opposite key while rolling brakes first.
    reverse_gear is the manual Q toggle: when on, W drives backwards and S brakes.
    fwd_speed is the speed along the car's nose in m/s (negative = rolling backwards).
    """
    if reverse_gear:
        return throttle, brake, True
    if throttle > 0 and brake > 0:
        return 0.0, 1.0, False  # both pressed: stop
    if brake > 0:  # S
        if fwd_speed > STOP_SPEED:
            return 0.0, brake, False  # still rolling forward: brake
        return REVERSE_THROTTLE, 0.0, True  # stopped or already backing up: reverse
    if throttle > 0:  # W
        if fwd_speed < -STOP_SPEED:
            return 0.0, 1.0, True  # rolling backwards: brake before driving forward
        return throttle, 0.0, False
    return 0.0, 0.0, fwd_speed < -STOP_SPEED  # nothing pressed: coast


def default_look(view):
    return {k: VIEWS[view][k] for k in ("yaw", "pitch", "dist")}


def camera_transform(view, look):
    """Camera position relative to the car for a view and a (yaw, pitch, dist) look state."""
    yaw, pitch, dist = look["yaw"], look["pitch"], look["dist"]
    if VIEWS[view]["mode"] == "look":
        return carla.Transform(carla.Location(x=0.9, y=0.0, z=1.3), carla.Rotation(pitch=pitch, yaw=yaw))
    p, t = math.radians(pitch), math.radians(yaw)
    loc = carla.Location(x=-dist * math.cos(p) * math.cos(t),
                         y=-dist * math.cos(p) * math.sin(t),
                         z=1.3 + dist * math.sin(p))
    return carla.Transform(loc, carla.Rotation(pitch=-pitch, yaw=yaw))  # always aimed at the car


class Shared:
    """State shared between the HTTP threads, the camera callback and the main loop."""

    def __init__(self):
        self.cond = threading.Condition()
        self.jpeg = None
        self.frame_id = 0
        self.frames_total = 0
        self.control = {"throttle": 0.0, "steer": 0.0, "brake": 0.0, "hand": False, "reverse": False}
        self.control_time = 0.0
        self.commands = queue.Queue()
        self.look_request = None  # latest camera look from the browser (newest wins)
        self.status = {"loading": True}
        self.roads = {"map": None, "points": []}
        self.collisions = 0
        self.last_collision = None  # (what was hit, time)
        self.started = time.time()
        self.stop = threading.Event()
        self.restart_map = None  # set when the browser asks for another map


S = Shared()


class Sim:
    def __init__(self, args):
        self.args = args
        self.client = carla.Client(args.host, args.port)
        self.client.set_timeout(60.0)
        self.world = None
        self.tm = None
        self.ego = None
        self.camera = None
        self.collision = None
        self.traffic = []
        self.view = args.view
        self.look = default_look(self.view)
        self.weather = args.weather
        self.autopilot = False
        self.map_name = ""
        self.slow = {}  # values refreshed a few times a second only (cost one server call each)
        self.slow_t = 0.0
        self.map_names = sorted(m for m in (short_map(x) for x in self.client.get_available_maps())
                                if m.startswith("Town"))
        self.weather_names = sorted(
            n for n in dir(carla.WeatherParameters)
            if n[0].isupper() and isinstance(getattr(carla.WeatherParameters, n), carla.WeatherParameters))

    # ---- building and tearing down the scene ----
    def setup(self, map_name=None):
        S.status = dict(S.status, loading=True)
        self.teardown()
        world = self.client.get_world()
        if map_name and short_map(world.get_map().name) != map_name:
            print(f"Loading map {map_name} ...", flush=True)
            world = self.client.load_world(map_name)
        self.remove_stale(world)
        settings = world.get_settings()
        if settings.synchronous_mode or settings.fixed_delta_seconds:
            settings.synchronous_mode = False
            settings.fixed_delta_seconds = None
            world.apply_settings(settings)
        self.world = world
        self.map_name = short_map(world.get_map().name)
        self.tm = self.client.get_trafficmanager(self.args.tm_port)
        self.tm.set_global_distance_to_leading_vehicle(2.5)
        if self.weather in self.weather_names:
            world.set_weather(getattr(carla.WeatherParameters, self.weather))
        S.collisions, S.last_collision = 0, None
        self.spawn_ego_and_traffic()
        self.build_roads()
        S.status = dict(S.status, loading=False)

    def build_roads(self):
        """Lane-centre points of the map, drawn as the minimap background (sent once per map)."""
        if S.roads["map"] == self.map_name:
            return
        flat = []
        for wp in self.world.get_map().generate_waypoints(ROAD_SPACING):
            if wp.lane_type == carla.LaneType.Driving:
                loc = wp.transform.location
                flat += [round(loc.x, 1), round(loc.y, 1)]
        S.roads = {"map": self.map_name, "points": flat}
        print(f"Minimap: {len(flat) // 2} road points for {self.map_name}.", flush=True)

    def remove_stale(self, world):
        """Remove cars/cameras left behind by an earlier viewer that crashed (CARLA keeps them)."""
        stale = [a for a in world.get_actors().filter("vehicle.*")
                 if a.attributes.get("role_name") in ("hero", "autopilot")]
        if not stale:
            return
        ids = {a.id for a in stale}
        cams = [c for c in world.get_actors().filter("sensor.*") if c.parent and c.parent.id in ids]
        print(f"Removing {len(stale)} cars and {len(cams)} sensors left over from an earlier run.", flush=True)
        self.client.apply_batch_sync([carla.command.SetAutopilot(a.id, False, self.args.tm_port) for a in stale], True)
        time.sleep(0.5)
        self.client.apply_batch_sync([carla.command.DestroyActor(a.id) for a in cams + stale], True)

    def spawn_ego_and_traffic(self):
        world = self.world
        points = world.get_map().get_spawn_points()
        random.shuffle(points)
        lib = world.get_blueprint_library()

        bp = lib.find(EGO_BLUEPRINT)
        bp.set_attribute("role_name", "hero")
        for i, tf in enumerate(points):
            self.ego = world.try_spawn_actor(bp, tf)
            if self.ego:
                points = points[i + 1:]
                break
        if not self.ego:
            raise RuntimeError("could not spawn the car: no free spawn point")
        self.autopilot = False
        self.make_camera()
        self.make_collision_sensor()

        if self.args.traffic > 0:
            cars = [b for b in lib.filter("vehicle.*") if int(b.get_attribute("number_of_wheels")) == 4]
            batch = []
            for tf in points[: self.args.traffic]:
                b = random.choice(cars)
                if b.has_attribute("color"):
                    b.set_attribute("color", random.choice(b.get_attribute("color").recommended_values))
                b.set_attribute("role_name", "autopilot")
                batch.append(carla.command.SpawnActor(b, tf).then(
                    carla.command.SetAutopilot(carla.command.FutureActor, True, self.args.tm_port)))
            for res in self.client.apply_batch_sync(batch, True):
                if not res.error:
                    self.traffic.append(res.actor_id)
            print(f"Spawned the car and {len(self.traffic)} traffic vehicles.", flush=True)

    def make_camera(self):
        if self.camera:
            self.camera.stop()
            self.camera.destroy()
            self.camera = None
        bp = self.world.get_blueprint_library().find("sensor.camera.rgb")
        bp.set_attribute("image_size_x", str(self.args.width))
        bp.set_attribute("image_size_y", str(self.args.height))
        bp.set_attribute("fov", str(VIEWS[self.view]["fov"]))
        bp.set_attribute("sensor_tick", f"{1.0 / self.args.fps:.4f}")
        tf = camera_transform(self.view, self.look)
        self.camera = self.world.spawn_actor(bp, tf, attach_to=self.ego, attachment_type=carla.AttachmentType.Rigid)
        self.camera.listen(self.on_image)

    def make_collision_sensor(self):
        bp = self.world.get_blueprint_library().find("sensor.other.collision")
        self.collision = self.world.spawn_actor(bp, carla.Transform(), attach_to=self.ego)
        self.collision.listen(self.on_collision)

    def on_collision(self, event):
        S.collisions += 1
        other = event.other_actor.type_id if event.other_actor is not None else "something"
        S.last_collision = (other, time.time())

    def on_image(self, image):
        arr = np.frombuffer(image.raw_data, dtype=np.uint8).reshape((image.height, image.width, 4))
        rgb = np.ascontiguousarray(arr[:, :, 2::-1])  # BGRA -> RGB
        buf = io.BytesIO()
        Image.fromarray(rgb).save(buf, "JPEG", quality=self.args.quality)
        with S.cond:
            S.jpeg = buf.getvalue()
            S.frame_id += 1
            S.frames_total += 1
            S.cond.notify_all()

    def teardown(self):
        try:
            for sensor in (self.camera, self.collision):
                if sensor:
                    sensor.stop()
            drivers = self.traffic + ([self.ego.id] if self.ego is not None else [])
            if drivers:
                # Take the cars off the Traffic Manager BEFORE destroying them. Otherwise its
                # background thread touches already-destroyed actors and aborts this whole process.
                self.client.apply_batch_sync(
                    [carla.command.SetAutopilot(i, False, self.args.tm_port) for i in drivers], True)
                time.sleep(0.5)
            ids = [a.id for a in (self.camera, self.collision, self.ego) if a is not None] + self.traffic
            if ids:
                self.client.apply_batch_sync([carla.command.DestroyActor(i) for i in ids], True)
        except RuntimeError as err:
            print(f"(cleanup: {err})", flush=True)
        self.camera = self.collision = self.ego = None
        self.traffic = []

    # ---- commands from the browser ----
    def set_view(self, name):
        self.view = name
        self.look = default_look(name)
        self.make_camera()

    def set_look(self, req):
        """Turn / zoom the camera. req has yaw, pitch, dist (degrees / meters); invalid parts are ignored."""
        try:
            yaw = float(req.get("yaw", self.look["yaw"]))
            pitch = float(req.get("pitch", self.look["pitch"]))
            dist = float(req.get("dist", self.look["dist"]))
        except (TypeError, ValueError):
            return
        if VIEWS[self.view]["mode"] == "orbit":
            yaw = (yaw + 180.0) % 360.0 - 180.0
            pitch, dist = clamp(pitch, 3.0, 90.0), clamp(dist, 3.0, 80.0)
        else:
            yaw, pitch, dist = clamp(yaw, -150.0, 150.0), clamp(pitch, -60.0, 60.0), 0.0
        self.look = {"yaw": yaw, "pitch": pitch, "dist": dist}
        if self.camera:
            # on an attached camera this moves it relative to the car
            self.camera.set_transform(camera_transform(self.view, self.look))

    def handle(self, cmd):
        action, value = cmd.get("action"), cmd.get("value")
        if action == "view" and value in VIEWS:
            self.set_view(value)
        elif action == "next_view":
            names = list(VIEWS)
            self.set_view(names[(names.index(self.view) + 1) % len(names)])
        elif action == "reset_view":
            self.look = default_look(self.view)
            self.set_look(self.look)
        elif action == "weather" and value in self.weather_names:
            self.weather = value
            self.world.set_weather(getattr(carla.WeatherParameters, value))
        elif action == "map" and value in self.map_names:
            if os.environ.get("CARLA_WEB_SUPERVISED") == "1":
                # Loading a map while the Traffic Manager is active can crash the CARLA client
                # library, so exit and let supervise.sh relaunch me on the new map (see main()).
                S.status = dict(S.status, loading=True)
                S.restart_map = value
                S.stop.set()
            else:
                self.setup(value)
        elif action == "respawn":
            self.setup(None)
        elif action == "autopilot":
            self.autopilot = (not self.autopilot) if value is None else bool(value)
            self.ego.set_autopilot(self.autopilot, self.args.tm_port)

    def apply_control(self):
        if self.autopilot:
            return
        c = S.control
        ctl = carla.VehicleControl()
        if time.time() - S.control_time > CONTROL_TIMEOUT:
            ctl.brake = 1.0  # nobody is steering: do not drive away
        else:
            v = self.ego.get_velocity()
            fwd = self.ego.get_transform().get_forward_vector()
            fwd_speed = v.x * fwd.x + v.y * fwd.y + v.z * fwd.z
            ctl.throttle, ctl.brake, ctl.reverse = drive_inputs(
                max(0.0, min(1.0, float(c["throttle"]))),
                max(0.0, min(1.0, float(c["brake"]))),
                bool(c["reverse"]), fwd_speed)
            ctl.steer = max(-1.0, min(1.0, float(c["steer"])))
            ctl.hand_brake = bool(c["hand"])
        self.ego.apply_control(ctl)

    def refresh_slow(self, location):
        """Values that cost a server call each: refreshed 4 times a second, not every loop."""
        now = time.time()
        if now - self.slow_t < 0.25:
            return
        self.slow_t = now
        wp = self.world.get_map().get_waypoint(location)
        at_light = self.ego.is_at_traffic_light()
        self.slow = {
            "speed_limit": round(self.ego.get_speed_limit()),
            "light": str(self.ego.get_traffic_light_state()).split(".")[-1] if at_light else None,
            "road": wp.road_id,
            "lane": wp.lane_id,
            "junction": bool(wp.is_junction),
        }

    def publish_status(self, fps):
        snap = self.world.get_snapshot()
        mine = snap.find(self.ego.id)
        tf = mine.get_transform() if mine else self.ego.get_transform()
        v = mine.get_velocity() if mine else self.ego.get_velocity()
        a = mine.get_acceleration() if mine else self.ego.get_acceleration()
        self.refresh_slow(tf.location)
        ctl = self.ego.get_control()

        cars, nearby = [], 0
        for actor_id in self.traffic:
            other = snap.find(actor_id)
            if other is None:
                continue
            p = other.get_transform().location
            cars.append([round(p.x, 1), round(p.y, 1)])
            if math.hypot(p.x - tf.location.x, p.y - tf.location.y) <= NEARBY_METERS:
                nearby += 1

        hit = None
        if S.last_collision:
            hit = {"with": S.last_collision[0], "ago": round(time.time() - S.last_collision[1])}

        S.status = dict(self.slow, **{
            "loading": False,
            "speed_kmh": round(3.6 * math.sqrt(v.x ** 2 + v.y ** 2 + v.z ** 2)),
            "accel": round(math.sqrt(a.x ** 2 + a.y ** 2 + a.z ** 2), 1),
            "heading": round(tf.rotation.yaw % 360),
            "pos": {"x": round(tf.location.x, 1), "y": round(tf.location.y, 1), "z": round(tf.location.z, 1)},
            "throttle": round(ctl.throttle, 2),
            "brake": round(ctl.brake, 2),
            "steer": round(ctl.steer, 2),
            "reverse": bool(ctl.reverse),
            "view": self.view,
            "mode": VIEWS[self.view]["mode"],
            "look": self.look,
            "views": list(VIEWS),
            "autopilot": self.autopilot,
            "map": self.map_name,
            "weather": self.weather,
            "fps": fps,
            "uptime": round(time.time() - S.started),
            "traffic": len(self.traffic),
            "nearby": nearby,
            "collisions": S.collisions,
            "last_collision": hit,
            "ego": {"x": round(tf.location.x, 1), "y": round(tf.location.y, 1), "yaw": round(tf.rotation.yaw, 1)},
            "cars": cars,
            "maps": self.map_names,
            "weathers": self.weather_names,
        })

    def run(self):
        last_t, last_frames, fps = time.time(), 0, 0
        while not S.stop.is_set():
            try:
                while True:
                    self.handle(S.commands.get_nowait())
            except queue.Empty:
                pass
            if not self.ego or not self.ego.is_alive:
                self.setup(None)
            try:
                req, S.look_request = S.look_request, None
                if req is not None:
                    self.set_look(req)
                self.apply_control()
                now = time.time()
                if now - last_t >= 1.0:
                    fps = round((S.frames_total - last_frames) / (now - last_t))
                    last_t, last_frames = now, S.frames_total
                self.publish_status(fps)
            except RuntimeError as err:  # e.g. the car vanished; rebuilt on the next loop
                print(f"(loop: {err})", flush=True)
            time.sleep(0.05)


# ---- web server ----
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            # read on every request, so edits to dashboard.html show up on a browser refresh
            with open(os.path.join(HERE, "dashboard.html"), "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif path == "/state":
            self._send(200, json.dumps(S.status).encode(), "application/json")
        elif path == "/roads":
            self._send(200, json.dumps(S.roads).encode(), "application/json")
        elif path == "/snapshot.jpg":
            with S.cond:
                data = S.jpeg
            if data:
                self._send(200, data, "image/jpeg")
            else:
                self._send(503, b"no frame yet", "text/plain")
        elif path == "/stream":
            self.stream()
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, b"bad json", "text/plain")
        if self.path == "/control":
            S.control = {k: data.get(k, S.control[k]) for k in S.control}
            S.control_time = time.time()
        elif self.path == "/look":
            S.look_request = data
        elif self.path == "/cmd":
            S.commands.put(data)
        else:
            return self._send(404, b"not found", "text/plain")
        self._send(200, b"ok", "text/plain")

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        last = -1
        try:
            while not S.stop.is_set():
                with S.cond:
                    S.cond.wait_for(lambda: S.frame_id != last or S.stop.is_set(), timeout=5)
                    data, last2 = S.jpeg, S.frame_id
                if data is None or last2 == last:
                    continue
                last = last2
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(data))
                self.wfile.write(data)
                self.wfile.write(b"\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="CARLA host (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=2000, help="CARLA RPC port (default 2000)")
    ap.add_argument("--tm-port", type=int, default=8000, help="Traffic Manager port (default 8000)")
    ap.add_argument("--bind", default="127.0.0.1", help="web server address (default 127.0.0.1; tunnel only)")
    ap.add_argument("--web-port", type=int, default=8765, help="web server port (default 8765)")
    ap.add_argument("--width", type=int, default=1024, help="video width (default 1024)")
    ap.add_argument("--height", type=int, default=576, help="video height (default 576)")
    ap.add_argument("--fps", type=int, default=20, help="video frames per second (default 20)")
    ap.add_argument("--quality", type=int, default=75, help="JPEG quality 30-95 (default 75; lower = less bandwidth)")
    ap.add_argument("--traffic", type=int, default=25, help="number of other cars (default 25)")
    ap.add_argument("--map", default=None, help="map to load at start, e.g. Town03 (default: current map)")
    ap.add_argument("--weather", default="ClearNoon", help="weather preset (default ClearNoon)")
    ap.add_argument("--view", default="chase", choices=list(VIEWS), help="start camera (default chase)")
    args = ap.parse_args()

    try:
        sim = Sim(args)
    except RuntimeError as err:
        sys.exit(f"Could not reach CARLA at {args.host}:{args.port}: {err}\nStart it first: ./start_server.sh")

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: S.stop.set())

    server = ThreadingHTTPServer((args.bind, args.web_port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Web viewer on http://{args.bind}:{args.web_port}  (open it through the SSH tunnel)", flush=True)

    try:
        sim.setup(args.map)
        sim.run()
    finally:
        print("Shutting down: removing the cars I created ...", flush=True)
        with S.cond:
            S.cond.notify_all()
        server.shutdown()
        sim.teardown()
        server.server_close()
        if S.restart_map:
            with open(RESTART_FILE, "w") as f:
                f.write(f"--map {S.restart_map} --weather {sim.weather} --view {sim.view}\n")
            print(f"Restarting on map {S.restart_map} ...", flush=True)
            sys.exit(RESTART_EXIT_CODE)
        print("Done.", flush=True)


if __name__ == "__main__":
    main()
