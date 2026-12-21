# CARLA 0.9.16 on this server, watched from your PC's browser

Everything runs on the server (the ML workstation): CARLA, a car, the traffic
and the camera. Your PC only needs a **web browser and an SSH tunnel**: no
Python, no CARLA package, so it works on a Mac too. You see the world as live
video and drive with the keyboard.

```
 YOUR PC                                         SERVER (131.123.237.31)
 browser -> http://localhost:8765 ==ssh tunnel==> web viewer (port 8765)
                                                    |-> CARLA (headless, on the GPU)
```

## Quick start

### 1. Start it (once per session)

**From your PC** (nothing to install, just `ssh`). Copy two small helper files once:
```
scp -r rashraf@131.123.237.31:/mnt/sdb/raiyan_auto_cl/CARLA_sim_experiment/carla_remote/client carla_client
```
Run that in a terminal **on your PC** (not on the server). Then in the `carla_client` folder:

| | Mac / Linux | Windows |
|---|---|---|
| Start CARLA + viewer, open tunnel and browser | `./watch.sh start` | `watch.bat start` |
| Open tunnel and browser again later (already running) | `./watch.sh` | `watch.bat` |
| Stop viewer and CARLA on the server | `./watch.sh stop` | `watch.bat stop` |

(On Mac/Linux run `chmod +x watch.sh` once.) It asks for your server password,
then opens **http://localhost:8765** in your browser. Keep that terminal open;
Ctrl-C closes the tunnel and leaves everything running on the server.

**Or by hand.** On the server:
```
cd /mnt/sdb/raiyan_auto_cl/CARLA_sim_experiment/carla_remote
./start_web.sh
```
and on your PC (any OS with `ssh`):
```
ssh -N -L 8765:127.0.0.1:8765 rashraf@131.123.237.31
```
then open http://localhost:8765.

### 2. Drive

| Key | Does |
|---|---|
| `W` / `S` or up / down arrow | accelerate / brake (hold `S` after stopping to reverse) |
| `A` `D` or left / right arrow | steer |
| `Space` | handbrake |
| `Q` | manual reverse gear on/off (`W` then drives backwards); rarely needed now |
| `P` | autopilot on/off |
| `C` or `1` `2` `3` | next camera / chase / hood / top-down |
| `V` | reset the camera angle |
| `M` | mouse capture on/off (move the mouse to look, `Esc` to release) |
| `R` | new car (also fixes a stuck or flipped car) |

**Look around with the mouse.** Hold the left button on the video and drag, like
a video game: the chase and top-down cameras orbit the car, the hood camera turns
your head. Scroll to zoom, double-click to reset. The *Camera* card on the right
has sliders for the same thing.

**The dashboard** next to the video shows: speed gauge with the speed limit,
throttle / brake / steering, traffic light, position, heading, road and lane,
nearby cars, collisions, a rotating minimap (click it to change range), and
the video frame rate. Weather and map are dropdowns in the *Scene* card.
**Changing the map restarts the viewer and takes about 10-20 seconds**; the page
says "Reconnecting ..." and comes back by itself, keeping your weather and camera.

The car brakes by itself if the browser stops sending input for 2 seconds
(closed laptop, lost connection), so it never drives off alone.

### 3. Stop

`./watch.sh stop` (or `watch.bat stop`) from your PC, or on the server
`./stop_web.sh --all`. This removes the cars and frees the GPU. Without
`--all`, `./stop_web.sh` stops only the viewer and leaves CARLA running.

## Options

Edit `config.env` on the server (then `./stop_web.sh && ./start_web.sh`), or add
options to the command, for example:

```
./start_web.sh --map Town03 --traffic 50
./start_web.sh --width 1280 --height 720 --quality 80 --fps 25
./start_web.sh --width 800 --height 450 --quality 55      # for a slow connection
```

| Option / setting | Default | Meaning |
|---|---|---|
| `--map` | current | Town01-05, Town10HD (`_Opt` = lighter version) |
| `--traffic` / `WEB_TRAFFIC` | 25 | other cars driving around |
| `--width` `--height` | 1024 x 576 | video size |
| `--quality` / `WEB_QUALITY` | 75 | JPEG quality 30-95 |
| `--fps` / `WEB_FPS` | 20 | frames per second |
| `--weather`, `--view` | ClearNoon, chase | starting weather and camera |
| `WEB_PORT` | 8765 | port on the server; use the same number in the tunnel |

**Bandwidth:** the default stream is about 1.1 MB/s (~9 Mbit/s). Lower the size
or quality if it stutters through the tunnel.

## What's in this folder

| File | Does |
|---|---|
| `start_web.sh` / `stop_web.sh` | start / stop the browser viewer (and CARLA if needed) |
| `status.sh` | what's running, ports, GPU, last log lines (`--test` also checks a camera) |
| `start_server.sh` / `stop_server.sh` | start / stop only CARLA (headless, in tmux) |
| `config.env` | all settings in one place |
| `web/carla_web.py` | the viewer: serves the page + video, drives the car, collects the status |
| `web/dashboard.html` | the page itself (dashboard, mouse look, minimap); edit it and refresh the browser |
| `web/supervise.sh` | restarts the viewer after a map change or a crash |
| `setup_env.sh` | one-time: creates the `carla` conda env (already done) |
| `client/watch.sh`, `watch.bat` | **for your PC:** tunnel + browser + start/stop |
| `client/tunnel.*`, `test_connection.py`, `requirements.txt` | optional, only for the Python-client route below |
| `logs/` | `latest.log` (CARLA), `web_latest.log` (viewer) |

Watch the live output: `tmux attach -t carla_web` (or `carla_server`), detach with Ctrl-b then d.

## Running your own Python code

Run your scripts **on the server**, where everything is already installed:
```
conda activate carla
python your_script.py          # connects to CARLA at 127.0.0.1:2000
```
Use VS Code Remote-SSH to edit and run from your PC. Your script can run next
to the web viewer (you'll see its cars in the browser), or you can stop the
viewer and use CARLA alone with `./start_server.sh`. CARLA's own examples are in
`/mnt/sdb/raiyan_auto_cl/v0916/PythonAPI/examples`. Open-window examples such as
`manual_control.py` need a display, so use the web viewer instead. Examples that
only collect data or run headless work fine.

### Optional: Python client on your own PC (Windows / Linux only)

The `carla` Python package has no macOS version and needs Python 3.10-3.12. If
you do want scripts running on a Windows/Linux PC, install `client/requirements.txt`,
forward **both** ports (`ssh -N -L 2000:127.0.0.1:2000 -L 2001:127.0.0.1:2001 ...`, or
`tunnel.bat` / `tunnel.sh`), and run `python test_connection.py`. Sensor data then
travels over the tunnel, so the browser route is usually smoother.

## Things to know

- **One viewer at a time.** Several browser tabs can watch, but they all share the same car and controls.
- **If something else already uses port 8765** (or 8080, which another program on this server holds), change `WEB_PORT` in `config.env` and in your tunnel command.
- **The page is only reachable through the SSH tunnel** (it listens on 127.0.0.1 and has no password). Don't change `--bind` to `0.0.0.0` unless the network is trusted.
- **Out of GPU memory or slow:** use `CARLA_QUALITY=Low` in `config.env`, fewer cars, or a smaller video size.
- **CARLA keeps cars of a crashed script.** The viewer removes its own leftovers when it starts.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Page won't load / "connection refused" | Tunnel window closed, or the viewer isn't running: `./status.sh` on the server. |
| `watch.sh`: "cannot listen to port 8765" | An old tunnel on your PC still holds it. Close it, or `lsof -i :8765`. |
| Page loads but the picture stays black or "Loading" | CARLA is still starting (up to a minute), or a map change is in progress. |
| Video stutters | Lower `--width/--height/--quality` (see Options). |
| Keys do nothing | Click the page once so it has focus. Keys are ignored while a dropdown is selected. |
| Viewer died | It restarts itself within seconds; details in `logs/web_latest.log`. |
| `start_web.sh`: "port 8765 is already in use" | Another program holds it: change `WEB_PORT`. |
