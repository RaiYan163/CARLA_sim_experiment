#!/usr/bin/env python3
"""Play CARLA from a web browser: up to 3 players (by default) driving in the same world.

Runs on the SERVER next to CARLA. It connects to CARLA, spawns traffic (NPC cars driven
by CARLA's Traffic Manager) and serves a web page (dashboard.html). Every browser that
joins becomes a player: it gets its own car, its own camera as live video, its own
controls and its own dashboard. All players share the world: they see each other's
cars (with name tags), the traffic, the weather and the map.

    python carla_web.py                      # defaults: CARLA 127.0.0.1:2000, web port 8765
    python carla_web.py --max-players 3 --traffic 40

The web server listens on 127.0.0.1 only by default, so it is reachable through an SSH
tunnel and nowhere else (see ../README.md for remote players). Set the environment
variable CARLA_WEB_JOIN_CODE to ask players for a code before they can join.
Stop it with Ctrl-C: it removes every car it created.
"""
import argparse
import hmac
import io
import json
import math
import os
import queue
import random
import re
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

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
    "cab": {"mode": "look", "yaw": 0.0, "pitch": 0.0, "dist": 0.0, "fov": 90},  # first person, driver's seat
    "hood": {"mode": "look", "yaw": 0.0, "pitch": 0.0, "dist": 0.0, "fov": 100},
    "top": {"mode": "orbit", "yaw": 0.0, "pitch": 90.0, "dist": 28.0, "fov": 90},
}
# The vehicles a player can pick. "cab" is the driver's eye position in metres from the vehicle's
# centre (x forward, y right, z up); each one was found by rendering the vehicle and looking at it.
# "scale" stretches the chase and top cameras so big vehicles do not hide the camera.
# (CarlaCola, the Fuso bus and the Cybertruck have no usable driver's seat, so they are not offered.)
VEHICLES = {
    "model3": {"label": "Tesla Model 3", "kind": "Car", "bp": "vehicle.tesla.model3",
               "cab": (-0.10, -0.37, 1.22), "scale": 1.0},
    "mustang": {"label": "Ford Mustang", "kind": "Car", "bp": "vehicle.ford.mustang",
                "cab": (-0.25, -0.35, 1.25), "scale": 1.0},
    "van": {"label": "Mercedes Sprinter", "kind": "Van", "bp": "vehicle.mercedes.sprinter",
            "cab": (0.90, -0.45, 1.85), "scale": 1.3},
    "ambulance": {"label": "Ambulance", "kind": "Van", "bp": "vehicle.ford.ambulance",
                  "cab": (0.90, -0.45, 1.70), "scale": 1.3},
    "truck": {"label": "Heavy truck (European HGV)", "kind": "Truck", "bp": "vehicle.carlamotors.european_hgv",
              "cab": (2.90, -0.50, 2.55), "scale": 1.9},
    "firetruck": {"label": "Fire truck", "kind": "Truck", "bp": "vehicle.carlamotors.firetruck",
                  "cab": (2.00, -0.50, 2.30), "scale": 1.6},
}
DEFAULT_VEHICLE = "model3"
# What the map picker shows. The viewer loads the "_Opt" (lighter) version of each town.
MAP_INFO = {
    "Town01": ("Town 01", "Small town with a river and bridges. Quiet, mostly single-lane roads."),
    "Town02": ("Town 02", "Small residential town: houses, shops and simple crossings."),
    "Town03": ("Town 03", "Busy city with a roundabout, tunnels, underpasses and hills."),
    "Town04": ("Town 04", "Countryside: a long highway loop through hills, plus a small town."),
    "Town05": ("Town 05", "Grid city with wide multi-lane roads, many crossings and a bridge."),
    "Town10HD": ("Town 10 HD", "Modern downtown with tall buildings and detailed streets. The heaviest map."),
}
# one colour per player slot: CARLA paint ("r,g,b") and the same colour for the web page
PLAYER_COLORS = [("230,57,70", "#e63946"), ("40,110,240", "#3b82f6"), ("30,180,90", "#22c55e"),
                 ("245,180,0", "#f5b400"), ("150,80,220", "#9650dc"), ("240,120,30", "#f0781e")]
RESTART_EXIT_CODE = 75  # tells supervise.sh to relaunch me on another map
RESTART_FILE = os.path.join(HERE, ".restart")
CONTROL_TIMEOUT = 2.0  # seconds without input from a player before their car brakes
PLAYER_TIMEOUT = 60.0  # seconds without any request from a player before their car is removed
NEARBY_METERS = 30.0  # "nearby cars" radius on the dashboard
TAG_METERS = 200.0  # name tags over other players' cars up to this distance
ROAD_SPACING = 2.5  # meters between lane-centre points sent for the minimap
STOP_SPEED = 0.5  # m/s: slower than this counts as stopped
REVERSE_THROTTLE = 0.7
PID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def short_map(name):
    return name.split("/")[-1]


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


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


def default_look(view, veh):
    look = {k: VIEWS[view][k] for k in ("yaw", "pitch", "dist")}
    look["dist"] = round(look["dist"] * veh["scale"], 1)  # bigger vehicles get a bigger orbit
    return look


def camera_transform(view, look, veh, offset=(0.0, 0.0, 0.0)):
    """Camera position relative to the vehicle for a view and a (yaw, pitch, dist) look state.
    offset moves the camera of a first-person view (forward, right, up) from its default seat."""
    yaw, pitch, dist = look["yaw"], look["pitch"], look["dist"]
    if VIEWS[view]["mode"] == "look":
        x, y, z = veh["cab"]  # the driver's eyes
        if view == "hood":  # centred, a little forward and up
            x, y, z = x + 0.6, 0.0, z + 0.1
        x, y, z = x + offset[0], y + offset[1], z + offset[2]
        return carla.Transform(carla.Location(x=x, y=y, z=z), carla.Rotation(pitch=pitch, yaw=yaw))
    p, t = math.radians(pitch), math.radians(yaw)
    loc = carla.Location(x=-dist * math.cos(p) * math.cos(t),
                         y=-dist * math.cos(p) * math.sin(t),
                         z=1.3 * veh["scale"] + dist * math.sin(p))
    return carla.Transform(loc, carla.Rotation(pitch=-pitch, yaw=yaw))  # always aimed at the vehicle


FOV_RANGE = (40.0, 120.0)  # degrees a player may choose
OFFSET_LIMITS = (2.0, 1.0, 1.0)  # metres the first-person camera may move: forward/back, left/right, up/down
HOLD_SECONDS = 3.0  # the editor must refresh its "hold my vehicle" request within this time


def parse_fov(raw):
    try:
        return clamp(float(raw), *FOV_RANGE)
    except (TypeError, ValueError):
        return None


def parse_offset(req, current):
    """Seat offset from a request with dx, dy, dz (missing or bad parts keep the current value)."""
    out = list(current)
    for i, key in enumerate(("dx", "dy", "dz")):
        if key in req:
            try:
                out[i] = round(clamp(float(req[key]), -OFFSET_LIMITS[i], OFFSET_LIMITS[i]), 3)
            except (TypeError, ValueError):
                pass
    return out


def clean_name(raw, slot):
    name = "".join(ch for ch in str(raw or "") if ch.isalnum() or ch in " _-.").strip()[:16]
    return name or f"Player {slot + 1}"


class Feed:
    """One player's video: the newest JPEG frame and a condition to wait for the next one."""

    def __init__(self):
        self.cond = threading.Condition()
        self.jpeg = None
        self.frame_id = 0
        self.frames_total = 0
        self.closed = False


class Player:
    def __init__(self, pid, name, slot, view, vehicle):
        self.pid, self.name, self.slot = pid, name, slot
        self.paint, self.color = PLAYER_COLORS[slot % len(PLAYER_COLORS)]
        self.feed = Feed()
        self.ego = self.camera = self.collision = None
        self.vehicle = vehicle  # key of VEHICLES
        self.view = view
        self.look = default_look(view, VEHICLES[vehicle])
        self.fov = None  # None = the view's own field of view
        self.offset = [0.0, 0.0, 0.0]  # seat position change of a first-person view (metres)
        self.hold_until = 0.0  # while the view editor is open the vehicle is held still until this time
        self.look_request = None  # newest camera look from the browser (newest wins)
        self.autopilot = False
        self.control = {"throttle": 0.0, "steer": 0.0, "brake": 0.0, "hand": False, "reverse": False}
        self.control_time = 0.0
        self.collisions = 0
        self.last_collision = None  # (what was hit, time)
        self.slow, self.slow_t = {}, 0.0  # values refreshed 4x a second (one server call each)
        self.fps, self.fps_t, self.fps_frames = 0, time.time(), 0
        self.status = {}
        self.last_seen = time.time()
        self.leaving = False
        self.joined_at = time.time()


class Shared:
    """State shared between the HTTP threads, the camera callbacks and the main loop."""

    def __init__(self):
        self.lock = threading.RLock()
        self.players = {}  # pid -> Player
        self.commands = queue.Queue()  # (pid, {"action": ..., "value": ...})
        self.roads = {"map": None, "points": []}
        self.world = {"loading": True}  # world-level status, also shown in the lobby
        self.max_players = 3
        self.join_code = ""
        self.started = time.time()
        self.stop = threading.Event()
        self.restart_map = None  # set when a player asks for another map
        self.init_map = None  # the map chosen in the lobby, before anything is loaded
        self.vehicles = dict(VEHICLES)  # the ones this CARLA install really has (set by Sim)
        self.ready = False  # a map is loaded and players can join


S = Shared()


def code_ok(code):
    return not S.join_code or hmac.compare_digest(str(code or ""), S.join_code)


def start_map(name, code):
    """The lobby's first step: choose the map. Only possible while nothing is loaded yet."""
    with S.lock:
        if S.ready:
            return 409, {"error": f"the game is already running on {S.world.get('map')}"}
        if not code_ok(code):
            return 403, {"error": "wrong join code"}
        if name not in S.world.get("maps", []):
            return 400, {"error": "unknown map"}
        if S.world.get("loading"):
            return 503, {"error": "a map is already loading"}
        S.init_map = name
        S.world = dict(S.world, loading=True, map=name)  # the page sees "loading" right away
    print(f"Map chosen in the lobby: {name}.", flush=True)
    return 200, {"ok": True}


def join(pid, name, code, vehicle):
    """Reserve a player slot. The main loop spawns the car. Returns (http code, reply)."""
    if not PID_RE.match(pid or ""):
        return 400, {"error": "bad player id"}
    with S.lock:
        p = S.players.get(pid)
        if p:  # same browser tab again (e.g. a page reload): keep the car
            p.last_seen, p.leaving = time.time(), False
            return 200, {"ok": True, "name": p.name, "color": p.color, "vehicle": p.vehicle}
        if not code_ok(code):
            return 403, {"error": "wrong join code"}
        if S.world.get("loading"):
            return 503, {"error": "the world is loading, try again in a few seconds"}
        if not S.ready:
            return 503, {"error": "choose a map first"}
        vehicle = vehicle if vehicle in S.vehicles else DEFAULT_VEHICLE
        if vehicle not in S.vehicles:
            vehicle = next(iter(S.vehicles))
        if len(S.players) >= S.max_players:
            return 409, {"error": f"the game is full ({S.max_players} players)"}
        slot = next(i for i in range(S.max_players + 1) if i not in {q.slot for q in S.players.values()})
        taken = {q.name for q in S.players.values()}
        name = clean_name(name, slot)
        if name in taken:
            name = f"{name[:13]} {slot + 1}"
        p = Player(pid, name, slot, S.world.get("default_view", "chase"), vehicle)
        S.players[pid] = p
    print(f"Player joined: {p.name} (slot {slot + 1}, {S.vehicles[vehicle]['label']}).", flush=True)
    return 200, {"ok": True, "name": p.name, "color": p.color, "vehicle": p.vehicle}


class Sim:
    def __init__(self, args):
        self.args = args
        self.client = carla.Client(args.host, args.port)
        self.client.set_timeout(60.0)
        self.world = None
        self.tm = None
        self.traffic = []
        self.weather = args.weather
        self.map_name = ""
        self.map_names = sorted(m for m in (short_map(x) for x in self.client.get_available_maps())
                                if m.startswith("Town"))
        self.weather_names = sorted(
            n for n in dir(carla.WeatherParameters)
            if n[0].isupper() and isinstance(getattr(carla.WeatherParameters, n), carla.WeatherParameters))
        # the vehicles this CARLA install really has
        lib = self.client.get_world().get_blueprint_library()
        S.vehicles = {k: v for k, v in VEHICLES.items() if len(lib.filter(v["bp"])) > 0}
        S.max_players = args.max_players
        S.join_code = os.environ.get("CARLA_WEB_JOIN_CODE", "")
        self.ready = False
        self.publish_world(loading=True)

    def map_choices(self):
        """One card per town for the lobby: the light (_Opt) version when there is one."""
        out = []
        for base, (title, desc) in MAP_INFO.items():
            name = base + "_Opt" if base + "_Opt" in self.map_names else base
            if name in self.map_names:
                out.append({"id": name, "title": title, "desc": desc})
        known = {c["id"] for c in out} | {c["id"].replace("_Opt", "") for c in out}
        for m in self.map_names:  # any other map this install has
            if m.replace("_Opt", "") not in known and m not in known:
                out.append({"id": m, "title": m, "desc": "Extra map."})
        return out

    def publish_world(self, loading=False):
        with S.lock:
            count = len(S.players)
        S.world = {
            "loading": loading,
            "ready": self.ready and not loading,
            "map": self.map_name,
            "weather": self.weather,
            "maps": self.map_names,
            "map_choices": self.map_choices(),
            "weathers": self.weather_names,
            "vehicles": [{"id": k, "label": v["label"], "kind": v["kind"]} for k, v in S.vehicles.items()],
            "players": count,
            "max_players": S.max_players,
            "needs_code": bool(S.join_code),
            "default_view": self.args.view,
            "uptime": round(time.time() - S.started),
        }
        S.ready = self.ready and not loading

    # ---- building and tearing down the world ----
    def setup(self, map_name=None):
        self.publish_world(loading=True)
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
        self.spawn_traffic()
        self.build_roads()
        self.ready = True
        self.publish_world(loading=False)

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
        """Remove cars/sensors left behind by an earlier viewer that crashed (CARLA keeps them)."""
        stale = [a for a in world.get_actors().filter("vehicle.*")
                 if a.attributes.get("role_name") in ("hero", "player", "autopilot")]
        if not stale:
            return
        ids = {a.id for a in stale}
        sensors = [c for c in world.get_actors().filter("sensor.*") if c.parent and c.parent.id in ids]
        print(f"Removing {len(stale)} cars and {len(sensors)} sensors left over from an earlier run.", flush=True)
        self.client.apply_batch_sync([carla.command.SetAutopilot(a.id, False, self.args.tm_port) for a in stale], True)
        time.sleep(0.5)
        self.client.apply_batch_sync([carla.command.DestroyActor(a.id) for a in sensors + stale], True)

    def spawn_traffic(self):
        if self.args.traffic <= 0:
            return
        lib = self.world.get_blueprint_library()
        points = self.world.get_map().get_spawn_points()
        random.shuffle(points)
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
        print(f"Spawned {len(self.traffic)} traffic cars (NPCs).", flush=True)

    def teardown(self):
        """Remove every car and sensor this viewer created (players and traffic)."""
        with S.lock:
            players = list(S.players.values())
        try:
            for p in players:
                for sensor in (p.camera, p.collision):
                    if sensor:
                        sensor.stop()
            drivers = self.traffic + [p.ego.id for p in players if p.ego is not None]
            if drivers:
                # Take the cars off the Traffic Manager BEFORE destroying them. Otherwise its
                # background thread touches already-destroyed actors and aborts this whole process.
                self.client.apply_batch_sync(
                    [carla.command.SetAutopilot(i, False, self.args.tm_port) for i in drivers], True)
                time.sleep(0.5)
            ids = [a.id for p in players for a in (p.camera, p.collision, p.ego) if a is not None] + self.traffic
            if ids:
                self.client.apply_batch_sync([carla.command.DestroyActor(i) for i in ids], True)
        except RuntimeError as err:
            print(f"(cleanup: {err})", flush=True)
        for p in players:
            p.camera = p.collision = p.ego = None
        self.traffic = []

    # ---- players ----
    def spawn_points_for(self, p):
        """Free spawn points, the ones near the other players first (so you can find each other)."""
        points = list(self.world.get_map().get_spawn_points())
        random.shuffle(points)
        with S.lock:
            others = [q.ego.get_transform().location for q in S.players.values()
                      if q is not p and q.ego is not None]
        if not others:
            return points
        ref = random.choice(others)
        dist = lambda tf: math.hypot(tf.location.x - ref.x, tf.location.y - ref.y)
        near = sorted((tf for tf in points if 12.0 < dist(tf) < 150.0), key=dist)[:10]
        return near + points

    def spawn_player(self, p):
        bp = self.world.get_blueprint_library().find(S.vehicles[p.vehicle]["bp"])
        bp.set_attribute("role_name", "player")
        if bp.has_attribute("color"):
            bp.set_attribute("color", p.paint)
        for tf in self.spawn_points_for(p):
            p.ego = self.world.try_spawn_actor(bp, tf)
            if p.ego:
                break
        if not p.ego:
            raise RuntimeError("could not spawn a car: no free spawn point")
        p.autopilot = False
        self.make_camera(p)
        lib = self.world.get_blueprint_library()
        p.collision = self.world.spawn_actor(lib.find("sensor.other.collision"), carla.Transform(), attach_to=p.ego)
        p.collision.listen(lambda event, p=p: self.on_collision(p, event))
        print(f"Spawned the {S.vehicles[p.vehicle]['label']} of {p.name}.", flush=True)

    def destroy_player_actors(self, p):
        try:
            for sensor in (p.camera, p.collision):
                if sensor:
                    sensor.stop()
            if p.ego is not None and p.autopilot:
                self.client.apply_batch_sync([carla.command.SetAutopilot(p.ego.id, False, self.args.tm_port)], True)
                time.sleep(0.3)  # see teardown(): the Traffic Manager must let go first
            ids = [a.id for a in (p.camera, p.collision, p.ego) if a is not None]
            if ids:
                self.client.apply_batch_sync([carla.command.DestroyActor(i) for i in ids], True)
        except RuntimeError as err:
            print(f"(removing {p.name}: {err})", flush=True)
        p.camera = p.collision = p.ego = None
        p.autopilot = False

    def remove_player(self, p):
        with S.lock:
            S.players.pop(p.pid, None)
        self.destroy_player_actors(p)
        with p.feed.cond:
            p.feed.closed = True
            p.feed.cond.notify_all()
        print(f"Player left: {p.name}.", flush=True)

    def make_camera(self, p):
        if p.camera:
            p.camera.stop()
            p.camera.destroy()
            p.camera = None
        bp = self.world.get_blueprint_library().find("sensor.camera.rgb")
        bp.set_attribute("image_size_x", str(self.args.width))
        bp.set_attribute("image_size_y", str(self.args.height))
        bp.set_attribute("fov", str(self.cam_fov(p)))
        bp.set_attribute("sensor_tick", f"{1.0 / self.args.fps:.4f}")
        tf = camera_transform(p.view, p.look, S.vehicles[p.vehicle], p.offset)
        p.camera = self.world.spawn_actor(bp, tf, attach_to=p.ego, attachment_type=carla.AttachmentType.Rigid)
        p.camera.listen(lambda image, p=p: self.on_image(p, image))

    def on_image(self, p, image):
        arr = np.frombuffer(image.raw_data, dtype=np.uint8).reshape((image.height, image.width, 4))
        rgb = np.ascontiguousarray(arr[:, :, 2::-1])  # BGRA -> RGB
        buf = io.BytesIO()
        Image.fromarray(rgb).save(buf, "JPEG", quality=self.args.quality)
        f = p.feed
        with f.cond:
            f.jpeg = buf.getvalue()
            f.frame_id += 1
            f.frames_total += 1
            f.cond.notify_all()

    def on_collision(self, p, event):
        p.collisions += 1
        other = event.other_actor
        what = "something"
        if other is not None:
            with S.lock:
                hit = [q.name for q in S.players.values() if q.ego is not None and q.ego.id == other.id]
            what = f"player {hit[0]}" if hit else other.type_id
        p.last_collision = (what, time.time())

    # ---- commands from a player's browser ----
    def cam_fov(self, p):
        return p.fov if p.fov is not None else VIEWS[p.view]["fov"]

    def set_view(self, p, name):
        p.view = name
        p.look = default_look(name, S.vehicles[p.vehicle])
        p.fov, p.offset = None, [0.0, 0.0, 0.0]  # a view starts from its defaults
        self.make_camera(p)

    def parse_look(self, p, req):
        """A clamped (yaw, pitch, dist) from a request, for p's current view; None if it is unusable."""
        try:
            yaw = float(req.get("yaw", p.look["yaw"]))
            pitch = float(req.get("pitch", p.look["pitch"]))
            dist = float(req.get("dist", p.look["dist"]))
        except (TypeError, ValueError, AttributeError):
            return None
        if VIEWS[p.view]["mode"] == "orbit":
            yaw = (yaw + 180.0) % 360.0 - 180.0
            pitch, dist = clamp(pitch, 3.0, 90.0), clamp(dist, 3.0, 80.0)
        else:
            yaw, pitch, dist = clamp(yaw, -150.0, 150.0), clamp(pitch, -60.0, 60.0), 0.0
        return {"yaw": yaw, "pitch": pitch, "dist": dist}

    def set_look(self, p, req):
        """Turn / zoom / move a player's camera. req has yaw, pitch, dist (and dx, dy, dz for the seat);
        invalid parts are ignored. The camera is not recreated, only moved."""
        look = self.parse_look(p, req)
        if look is None:
            return
        p.look = look
        p.offset = parse_offset(req, p.offset)
        if p.camera:
            # on an attached camera this moves it relative to the car
            p.camera.set_transform(camera_transform(p.view, p.look, S.vehicles[p.vehicle], p.offset))

    def apply_view(self, p, req):
        """Switch to a saved view: base view, angle, field of view and seat position in one go."""
        view = req.get("view")
        if view not in VIEWS:
            return
        p.view = view
        p.look = default_look(view, S.vehicles[p.vehicle])
        look = self.parse_look(p, req)
        if look is not None:
            p.look = look
        p.fov = parse_fov(req.get("fov")) if req.get("fov") is not None else None
        p.offset = parse_offset(req, [0.0, 0.0, 0.0])
        self.make_camera(p)

    def handle(self, p, cmd):
        action, value = cmd.get("action"), cmd.get("value")
        if action == "view" and value in VIEWS:
            self.set_view(p, value)
        elif action == "next_view":
            names = list(VIEWS)
            self.set_view(p, names[(names.index(p.view) + 1) % len(names)])
        elif action == "reset_view":
            self.set_view(p, p.view)  # angle, field of view and seat back to the view's defaults
        elif action == "fov":
            fov = parse_fov(value)
            if fov is not None and fov != p.fov:
                p.fov = fov
                self.make_camera(p)  # the field of view is a camera setting, so it is recreated
        elif action == "apply_view" and isinstance(value, dict):
            self.apply_view(p, value)
        elif action == "hold":  # the view editor is open: keep this vehicle still (other players play on)
            if value:
                p.hold_until = time.time() + HOLD_SECONDS
                if p.autopilot:
                    p.autopilot = False
                    p.ego.set_autopilot(False, self.args.tm_port)
            else:
                p.hold_until = 0.0
        elif action == "respawn":
            self.destroy_player_actors(p)
            self.spawn_player(p)
        elif action == "vehicle" and value in S.vehicles:  # switch vehicle: a new one appears at a free spawn point
            p.vehicle = value
            p.look = default_look(p.view, S.vehicles[value])
            p.fov, p.offset = None, [0.0, 0.0, 0.0]  # the page re-applies the saved view for this vehicle
            self.destroy_player_actors(p)
            self.spawn_player(p)
            print(f"{p.name} switched to the {S.vehicles[value]['label']}.", flush=True)
        elif action == "autopilot":
            p.autopilot = (not p.autopilot) if value is None else bool(value)
            p.ego.set_autopilot(p.autopilot, self.args.tm_port)
        elif action == "weather" and value in self.weather_names:  # shared by everyone
            self.weather = value
            self.world.set_weather(getattr(carla.WeatherParameters, value))
            print(f"{p.name} changed the weather to {value}.", flush=True)
        elif action == "map" and value in self.map_names:  # restarts the game for everyone
            print(f"{p.name} asked for map {value}.", flush=True)
            if os.environ.get("CARLA_WEB_SUPERVISED") == "1":
                # Loading a map while the Traffic Manager is active can crash the CARLA client
                # library, so exit and let supervise.sh relaunch me on the new map (see main()).
                self.publish_world(loading=True)
                S.restart_map = value
                S.stop.set()
            else:
                self.setup(value)

    def apply_control(self, p):
        if p.autopilot:
            return
        c = p.control
        ctl = carla.VehicleControl()
        if time.time() < p.hold_until:
            ctl.brake, ctl.hand_brake = 1.0, True  # the view editor is open: stay put
        elif time.time() - p.control_time > CONTROL_TIMEOUT:
            ctl.brake = 1.0  # nobody is steering this car: do not let it drive away
        else:
            v = p.ego.get_velocity()
            fwd = p.ego.get_transform().get_forward_vector()
            fwd_speed = v.x * fwd.x + v.y * fwd.y + v.z * fwd.z
            ctl.throttle, ctl.brake, ctl.reverse = drive_inputs(
                clamp(float(c["throttle"]), 0.0, 1.0), clamp(float(c["brake"]), 0.0, 1.0),
                bool(c["reverse"]), fwd_speed)
            ctl.steer = clamp(float(c["steer"]), -1.0, 1.0)
            ctl.hand_brake = bool(c["hand"])
        p.ego.apply_control(ctl)

    # ---- status for each player's dashboard ----
    def refresh_slow(self, p, location):
        now = time.time()
        if now - p.slow_t < 0.25:
            return
        p.slow_t = now
        wp = self.world.get_map().get_waypoint(location)
        at_light = p.ego.is_at_traffic_light()
        p.slow = {
            "speed_limit": round(p.ego.get_speed_limit()),
            "light": str(p.ego.get_traffic_light_state()).split(".")[-1] if at_light else None,
            "road": wp.road_id,
            "lane": wp.lane_id,
            "junction": bool(wp.is_junction),
        }

    def name_tags(self, p, snap, roster):
        """Where the other players' cars appear in this player's video (0..1 across and down)."""
        cam = snap.find(p.camera.id) if p.camera else None
        if cam is None:
            return []
        to_cam = np.array(cam.get_transform().get_inverse_matrix())
        w, h = self.args.width, self.args.height
        focal = (w / 2.0) / math.tan(math.radians(self.cam_fov(p)) / 2.0)
        tags = []
        for o in roster:
            if o["pid"] == p.pid:
                continue
            x, y, z, _ = to_cam @ np.array([o["x"], o["y"], o["z"] + 2.2, 1.0])  # 2.2 m above the car
            if x < 1.0 or x > TAG_METERS:
                continue  # behind the camera or too far
            u, v = 0.5 + (y / x) * focal / w, 0.5 - (z / x) * focal / h
            if -0.05 < u < 1.05 and -0.05 < v < 1.05:
                tags.append({"name": o["name"], "color": o["color"], "u": round(u, 4), "v": round(v, 4),
                             "dist": round(math.sqrt(x * x + y * y + z * z))})
        return tags

    def publish_player(self, p, snap, roster, traffic_xy):
        me = next(o for o in roster if o["pid"] == p.pid)
        mine = snap.find(p.ego.id)
        tf = mine.get_transform() if mine else p.ego.get_transform()
        a = mine.get_acceleration() if mine else p.ego.get_acceleration()
        self.refresh_slow(p, tf.location)
        ctl = p.ego.get_control()
        nearby = sum(1 for x, y in traffic_xy if math.hypot(x - me["x"], y - me["y"]) <= NEARBY_METERS)
        players = []
        for o in roster:
            d = math.hypot(o["x"] - me["x"], o["y"] - me["y"])
            if o["pid"] != p.pid and d <= NEARBY_METERS:
                nearby += 1
            players.append({k: o[k] for k in ("name", "color", "x", "y", "yaw", "speed_kmh", "collisions", "autopilot")}
                           | {"you": o["pid"] == p.pid, "dist": round(d)})
        hit = None
        if p.last_collision:
            hit = {"with": p.last_collision[0], "ago": round(time.time() - p.last_collision[1])}
        try:
            tags = self.name_tags(p, snap, roster)
        except (RuntimeError, ValueError) as err:
            print(f"(name tags: {err})", flush=True)
            tags = []
        p.status = dict(S.world, **p.slow, **{
            "joined": True,
            "loading": False,
            "you": {"name": p.name, "color": p.color, "slot": p.slot},
            "vehicle": p.vehicle,
            "speed_kmh": me["speed_kmh"],
            "accel": round(math.sqrt(a.x ** 2 + a.y ** 2 + a.z ** 2), 1),
            "heading": round(tf.rotation.yaw % 360),
            "pos": {"x": me["x"], "y": me["y"], "z": me["z"]},
            "throttle": round(ctl.throttle, 2),
            "brake": round(ctl.brake, 2),
            "steer": round(ctl.steer, 2),
            "reverse": bool(ctl.reverse),
            "view": p.view,
            "mode": VIEWS[p.view]["mode"],
            "look": p.look,
            "fov": self.cam_fov(p),
            "offset": p.offset,
            "holding": time.time() < p.hold_until,
            "views": list(VIEWS),
            "autopilot": p.autopilot,
            "fps": p.fps,
            "traffic": len(self.traffic),
            "nearby": nearby,
            "collisions": p.collisions,
            "last_collision": hit,
            "ego": {"x": me["x"], "y": me["y"], "yaw": me["yaw"]},
            "cars": [[x, y] for x, y in traffic_xy],
            "roster": players,
            "tags": tags,
        })

    def step_players(self, players):
        now = time.time()
        snap = self.world.get_snapshot()
        roster = []
        for p in players:
            # commands and camera moves first, so the status below reflects them
            req, p.look_request = p.look_request, None
            if req is not None:
                self.set_look(p, req)
            self.apply_control(p)
            if now - p.fps_t >= 1.0:
                p.fps = round((p.feed.frames_total - p.fps_frames) / (now - p.fps_t))
                p.fps_t, p.fps_frames = now, p.feed.frames_total
            mine = snap.find(p.ego.id)
            tf = mine.get_transform() if mine else p.ego.get_transform()
            v = mine.get_velocity() if mine else p.ego.get_velocity()
            roster.append({"pid": p.pid, "name": p.name, "color": p.color, "slot": p.slot,
                           "x": round(tf.location.x, 1), "y": round(tf.location.y, 1), "z": round(tf.location.z, 1),
                           "yaw": round(tf.rotation.yaw, 1),
                           "speed_kmh": round(3.6 * math.sqrt(v.x ** 2 + v.y ** 2 + v.z ** 2)),
                           "collisions": p.collisions, "autopilot": p.autopilot})
        roster.sort(key=lambda o: o["slot"])
        traffic_xy = []
        for actor_id in self.traffic:
            other = snap.find(actor_id)
            if other is not None:
                loc = other.get_transform().location
                traffic_xy.append((round(loc.x, 1), round(loc.y, 1)))
        for p in players:
            try:
                self.publish_player(p, snap, roster, traffic_xy)
            except RuntimeError as err:
                print(f"(status of {p.name}: {err})", flush=True)

    def run(self):
        while not S.stop.is_set():
            if not self.ready:
                # Lobby: nothing is loaded. Wait for someone to choose a map in the browser.
                req, S.init_map = S.init_map, None
                if req:
                    try:
                        self.setup(req)
                    except RuntimeError as err:
                        print(f"(could not load {req}: {err})", flush=True)
                        self.publish_world()
                else:
                    self.publish_world()
                time.sleep(0.2)
                continue
            self.publish_world()
            with S.lock:
                players = list(S.players.values())
            now = time.time()
            # players arriving, leaving, or whose car vanished
            for p in players:
                try:
                    if p.leaving or now - p.last_seen > PLAYER_TIMEOUT:
                        self.remove_player(p)
                    elif p.ego is None:
                        self.spawn_player(p)
                    elif not p.ego.is_alive:
                        self.destroy_player_actors(p)
                        self.spawn_player(p)
                except RuntimeError as err:
                    print(f"(player {p.name}: {err})", flush=True)
            # commands from the browsers
            try:
                while True:
                    pid, cmd = S.commands.get_nowait()
                    p = S.players.get(pid)
                    if p is not None and p.ego is not None:
                        try:
                            self.handle(p, cmd)
                        except RuntimeError as err:
                            print(f"(command from {p.name}: {err})", flush=True)
            except queue.Empty:
                pass
            if S.stop.is_set():
                break
            with S.lock:
                ready = [p for p in S.players.values() if p.ego is not None and p.ego.is_alive]
            if ready:
                try:
                    self.step_players(ready)
                except RuntimeError as err:  # e.g. a car vanished; handled on the next loop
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

    def _json(self, code, obj):
        self._send(code, json.dumps(obj).encode(), "application/json")

    def _player(self):
        """The player this request belongs to (?pid=...), marked as still here."""
        pid = parse_qs(urlparse(self.path).query).get("pid", [""])[0]
        p = S.players.get(pid)
        if p is not None:
            p.last_seen = time.time()
        return pid, p

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            # read on every request, so edits to dashboard.html show up on a browser refresh
            with open(os.path.join(HERE, "dashboard.html"), "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif path == "/info":
            self._json(200, S.world)
        elif path == "/state":
            pid, p = self._player()
            if p is None:
                self._json(200, dict(S.world, joined=False))
            elif not p.status:
                self._json(200, dict(S.world, joined=True, spawning=True))
            else:
                self._json(200, p.status)
        elif path == "/roads":
            self._json(200, S.roads)
        elif path == "/snapshot.jpg":
            _, p = self._player()
            data = p.feed.jpeg if p else None
            if data:
                self._send(200, data, "image/jpeg")
            else:
                self._send(503, b"no frame yet", "text/plain")
        elif path == "/stream":
            _, p = self._player()
            if p is None:
                self._send(404, b"join first", "text/plain")
            else:
                self.stream(p)
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, b"bad json", "text/plain")
        if not isinstance(data, dict):
            return self._send(400, b"bad json", "text/plain")
        if path == "/join":
            code, reply = join(str(data.get("pid", "")), data.get("name"), data.get("code"),
                               str(data.get("vehicle", "")))
            return self._json(code, reply)
        if path == "/setmap":  # the lobby's first step; only works while no map is loaded yet
            code, reply = start_map(str(data.get("map", "")), data.get("code"))
            return self._json(code, reply)
        pid, p = self._player()
        if p is None:
            return self._send(404, b"join first", "text/plain")
        if path == "/control":
            p.control = {k: data.get(k, p.control[k]) for k in p.control}
            p.control_time = time.time()
        elif path == "/look":
            p.look_request = data
        elif path == "/cmd":
            S.commands.put((pid, data))
        elif path == "/leave":
            p.leaving = True
        else:
            return self._send(404, b"not found", "text/plain")
        self._send(200, b"ok", "text/plain")

    def stream(self, p):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        f, last = p.feed, -1
        try:
            while not S.stop.is_set() and not f.closed:
                with f.cond:
                    f.cond.wait_for(lambda: f.frame_id != last or f.closed or S.stop.is_set(), timeout=5)
                    data, last2 = f.jpeg, f.frame_id
                if data is None or last2 == last:
                    continue
                last = last2
                p.last_seen = time.time()  # an open video stream means the tab is still open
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
    ap.add_argument("--traffic", type=int, default=25, help="number of NPC cars (default 25)")
    ap.add_argument("--max-players", type=int, default=3, help="players who can join at once (default 3)")
    ap.add_argument("--map", default=None,
                    help="load this map at start, e.g. Town03, and skip the map picker; 'current' keeps the map "
                         "CARLA already has (default: nothing is loaded until someone picks a map in the browser)")
    ap.add_argument("--weather", default="ClearNoon", help="weather preset (default ClearNoon)")
    ap.add_argument("--view", default="chase", choices=list(VIEWS), help="first camera of a new player (default chase)")
    args = ap.parse_args()
    args.max_players = clamp(args.max_players, 1, len(PLAYER_COLORS))

    try:
        sim = Sim(args)
    except RuntimeError as err:
        sys.exit(f"Could not reach CARLA at {args.host}:{args.port}: {err}\nStart it first: ./start_server.sh")

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: S.stop.set())

    server = ThreadingHTTPServer((args.bind, args.web_port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    code_note = ", join code required" if S.join_code else ""
    print(f"Web viewer on http://{args.bind}:{args.web_port}  (up to {args.max_players} players{code_note})", flush=True)

    try:
        if args.map:
            sim.setup(None if args.map == "current" else args.map)
        else:
            print("Waiting in the lobby: nobody has picked a map yet.", flush=True)
            sim.publish_world()
        sim.run()
    finally:
        print("Shutting down: removing the cars I created ...", flush=True)
        with S.lock:
            players = list(S.players.values())
        for p in players:
            with p.feed.cond:
                p.feed.closed = True
                p.feed.cond.notify_all()
        server.shutdown()
        sim.teardown()
        server.server_close()
        if S.restart_map:
            with open(RESTART_FILE, "w") as f:
                f.write(f"--map {S.restart_map} --weather {sim.weather}\n")
            print(f"Restarting on map {S.restart_map} ...", flush=True)
            sys.exit(RESTART_EXIT_CODE)
        print("Done.", flush=True)


if __name__ == "__main__":
    main()
