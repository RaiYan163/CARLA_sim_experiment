#!/usr/bin/env python3
"""Watch and drive CARLA from a web browser.

Runs on the SERVER next to CARLA. It connects to CARLA, spawns a car (plus some
traffic) and a camera, and serves a web page that shows the camera as live
video. The keyboard in the browser drives the car. Open the page on your PC
through an SSH tunnel (see ../README.md).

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

# camera position relative to the car: (x forward, y right, z up, pitch down, attachment)
VIEWS = {
    "chase": (-6.5, 0.0, 2.8, -12.0, carla.AttachmentType.SpringArm),
    "hood": (0.9, 0.0, 1.3, 0.0, carla.AttachmentType.Rigid),
    "top": (0.0, 0.0, 28.0, -90.0, carla.AttachmentType.Rigid),
}
EGO_BLUEPRINT = "vehicle.tesla.model3"
RESTART_EXIT_CODE = 75  # tells supervise.sh to relaunch me on another map
RESTART_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".restart")
CONTROL_TIMEOUT = 2.0  # seconds without browser input before the car brakes


def short_map(name):
    return name.split("/")[-1]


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
        self.status = {"loading": True}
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
        self.traffic = []
        self.view = args.view
        self.weather = args.weather
        self.autopilot = False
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
        self.tm = self.client.get_trafficmanager(self.args.tm_port)
        self.tm.set_global_distance_to_leading_vehicle(2.5)
        if self.weather in self.weather_names:
            world.set_weather(getattr(carla.WeatherParameters, self.weather))
        self.spawn_ego_and_traffic()
        S.status = dict(S.status, loading=False)

    def remove_stale(self, world):
        """Remove cars/cameras left behind by an earlier viewer that crashed (CARLA keeps them)."""
        stale = [a for a in world.get_actors().filter("vehicle.*")
                 if a.attributes.get("role_name") in ("hero", "autopilot")]
        if not stale:
            return
        ids = {a.id for a in stale}
        cams = [c for c in world.get_actors().filter("sensor.camera.rgb") if c.parent and c.parent.id in ids]
        print(f"Removing {len(stale)} cars and {len(cams)} cameras left over from an earlier run.", flush=True)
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
        x, y, z, pitch, attach = VIEWS[self.view]
        bp = self.world.get_blueprint_library().find("sensor.camera.rgb")
        bp.set_attribute("image_size_x", str(self.args.width))
        bp.set_attribute("image_size_y", str(self.args.height))
        bp.set_attribute("fov", "100" if self.view == "hood" else "90")
        bp.set_attribute("sensor_tick", f"{1.0 / self.args.fps:.4f}")
        tf = carla.Transform(carla.Location(x=x, y=y, z=z), carla.Rotation(pitch=pitch))
        self.camera = self.world.spawn_actor(bp, tf, attach_to=self.ego, attachment_type=attach)
        self.camera.listen(self.on_image)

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
            if self.camera:
                self.camera.stop()
            drivers = self.traffic + ([self.ego.id] if self.ego is not None else [])
            if drivers:
                # Take the cars off the Traffic Manager BEFORE destroying them. Otherwise its
                # background thread touches already-destroyed actors and aborts this whole process.
                self.client.apply_batch_sync(
                    [carla.command.SetAutopilot(i, False, self.args.tm_port) for i in drivers], True)
                time.sleep(0.5)
            ids = [a.id for a in (self.camera, self.ego) if a is not None] + self.traffic
            if ids:
                self.client.apply_batch_sync([carla.command.DestroyActor(i) for i in ids], True)
        except RuntimeError as err:
            print(f"(cleanup: {err})", flush=True)
        self.camera = self.ego = None
        self.traffic = []

    # ---- commands from the browser ----
    def handle(self, cmd):
        action, value = cmd.get("action"), cmd.get("value")
        if action == "view" and value in VIEWS:
            self.view = value
            self.make_camera()
        elif action == "next_view":
            names = list(VIEWS)
            self.view = names[(names.index(self.view) + 1) % len(names)]
            self.make_camera()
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
            ctl.throttle = max(0.0, min(1.0, float(c["throttle"])))
            ctl.steer = max(-1.0, min(1.0, float(c["steer"])))
            ctl.brake = max(0.0, min(1.0, float(c["brake"])))
            ctl.hand_brake = bool(c["hand"])
            ctl.reverse = bool(c["reverse"])
        self.ego.apply_control(ctl)

    def publish_status(self, fps):
        v = self.ego.get_velocity()
        S.status = {
            "loading": False,
            "speed_kmh": round(3.6 * math.sqrt(v.x ** 2 + v.y ** 2 + v.z ** 2)),
            "view": self.view,
            "autopilot": self.autopilot,
            "reverse": bool(S.control["reverse"]),
            "map": short_map(self.world.get_map().name),
            "weather": self.weather,
            "fps": fps,
            "traffic": len(self.traffic),
            "maps": self.map_names,
            "weathers": self.weather_names,
            "views": list(VIEWS),
        }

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
            self._send(200, PAGE.encode(), "text/html; charset=utf-8")
        elif path == "/state":
            self._send(200, json.dumps(S.status).encode(), "application/json")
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


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>CARLA</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  html,body{margin:0;height:100%;background:#0b0d10;color:#e6e8eb;font:14px system-ui,sans-serif}
  #wrap{position:relative;display:flex;flex-direction:column;height:100%}
  #stage{position:relative;flex:1;min-height:0;display:flex;align-items:center;justify-content:center;background:#000}
  #v{max-width:100%;max-height:100%;object-fit:contain}
  #hud{position:absolute;left:12px;top:12px;padding:8px 12px;border-radius:8px;background:rgba(0,0,0,.55);
       font-variant-numeric:tabular-nums;line-height:1.5;pointer-events:none}
  #speed{font-size:30px;font-weight:600}
  #msg{position:absolute;inset:0;display:none;align-items:center;justify-content:center;font-size:20px;background:rgba(0,0,0,.6)}
  #bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:8px 12px;background:#14171c;border-top:1px solid #262b33}
  select,button{background:#1d222a;color:inherit;border:1px solid #333a45;border-radius:6px;padding:5px 9px;font:inherit;cursor:pointer}
  button:hover,select:hover{border-color:#5b8def}
  button.on{background:#2b4a8a;border-color:#5b8def}
  .help{margin-left:auto;color:#9aa3af;font-size:12px}
  kbd{background:#252b34;border-radius:4px;padding:1px 5px;font-size:11px}
</style></head><body><div id="wrap">
  <div id="stage">
    <img id="v" alt="CARLA view">
    <div id="hud"><div id="speed">0 km/h</div><div id="info"></div></div>
    <div id="msg">Loading ...</div>
  </div>
  <div id="bar">
    <label>View <select id="view"></select></label>
    <label>Weather <select id="weather"></select></label>
    <label>Map <select id="map"></select></label>
    <button id="auto">Autopilot (P)</button>
    <button id="resp">New car (R)</button>
    <button id="full">Fullscreen</button>
    <span class="help"><kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd> / arrows drive &nbsp;
      <kbd>Space</kbd> handbrake &nbsp;<kbd>Q</kbd> reverse &nbsp;<kbd>C</kbd> camera</span>
  </div></div>
<script>
const $ = id => document.getElementById(id);
const post = (url, obj) => fetch(url, {method:'POST', body: JSON.stringify(obj)}).catch(()=>{});
const cmd = (action, value) => post('/cmd', {action, value});

function connectStream(){ $('v').src = '/stream?' + Date.now(); }
$('v').onerror = () => setTimeout(connectStream, 1000);
connectStream();

// ---- keyboard ----
const down = {};
let reverse = false, steer = 0;
const norm = k => ({arrowup:'w', arrowdown:'s', arrowleft:'a', arrowright:'d'}[k] || k);
addEventListener('keydown', e => {
  if (e.target.tagName === 'SELECT' || e.ctrlKey || e.metaKey || e.altKey) return;
  const k = norm(e.key.toLowerCase());
  if ('wasd '.includes(k) && k.length === 1) e.preventDefault();
  if (!e.repeat) {
    if (k === 'q') reverse = !reverse;
    if (k === 'p') cmd('autopilot');
    if (k === 'c') cmd('next_view');
    if (k === 'r') cmd('respawn');
  }
  down[k] = true;
});
addEventListener('keyup', e => { down[norm(e.key.toLowerCase())] = false; });
addEventListener('blur', () => { for (const k in down) down[k] = false; });

let busy = false;
setInterval(() => {
  const target = (down.d ? 1 : 0) - (down.a ? 1 : 0);
  if (target) steer += Math.sign(target) * 0.12; else steer *= 0.5;
  steer = Math.max(-0.7, Math.min(0.7, steer));
  if (Math.abs(steer) < 0.02 && !target) steer = 0;
  if (busy) return;
  busy = true;
  fetch('/control', {method:'POST', body: JSON.stringify({
      throttle: down.w ? 1 : 0, steer, brake: down.s ? 1 : 0, hand: !!down[' '], reverse})})
    .catch(()=>{}).finally(() => busy = false);
}, 60);

// ---- buttons and status ----
$('auto').onclick = () => cmd('autopilot');
$('resp').onclick = () => cmd('respawn');
$('full').onclick = () => ($('stage').requestFullscreen && $('stage').requestFullscreen());
for (const id of ['view', 'weather', 'map'])
  $(id).onchange = e => { cmd(id, e.target.value); e.target.blur(); };

function fill(sel, items, current){
  if (sel.options.length !== items.length)
    sel.replaceChildren(...items.map(i => new Option(i, i)));
  if (document.activeElement !== sel) sel.value = current;
}
async function poll(){
  try {
    const s = await (await fetch('/state')).json();
    $('msg').textContent = 'Loading ...';
    $('msg').style.display = s.loading ? 'flex' : 'none';
    if (!s.loading) {
      $('speed').textContent = s.speed_kmh + ' km/h' + (reverse ? '  (R)' : '');
      $('info').textContent = `${s.map} · ${s.weather} · ${s.fps} fps · ${s.traffic} other cars` +
                              (s.autopilot ? ' · AUTOPILOT' : '');
      $('auto').classList.toggle('on', s.autopilot);
      fill($('view'), s.views, s.view); fill($('weather'), s.weathers, s.weather); fill($('map'), s.maps, s.map);
    }
  } catch (e) { $('msg').textContent = 'Reconnecting ... (a map change takes about 10 s)'; $('msg').style.display = 'flex'; }
  setTimeout(poll, 500);
}
poll();
</script></body></html>
"""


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
