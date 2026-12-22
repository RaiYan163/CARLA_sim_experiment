# CARLA 0.9.16 on this server, played from your PC's browser (up to 3 players)

Everything runs on the server (the ML workstation): CARLA, the cars, the NPC
traffic and the cameras. Each player only needs a **web browser and a way to
reach the server** (an SSH tunnel): no Python, no CARLA package, so it works on
a Mac too. Each player sees their own car as live video and drives with the
keyboard; everyone drives in the same world.

```
 PLAYER 1's PC                                   SERVER (131.123.237.31)
 browser -> http://localhost:8765 ==ssh tunnel==> web viewer (port 8765) --> CARLA (headless, GPU)
 PLAYER 2's PC                                        |  one car + camera + video per player
 browser -> http://localhost:8765 ==ssh tunnel==>     |  25 NPC cars shared by everyone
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

The page asks for **your name**, then gives you your own car (each player has a
colour: red, blue, green). Close the tab or press *Leave* to free your slot.

### 2. Drive

| Key | Does |
|---|---|
| `W` / `S` or up / down arrow | accelerate / brake (hold `S` after stopping to reverse) |
| `A` `D` or left / right arrow | steer |
| `Space` | handbrake |
| `Q` | manual reverse gear on/off (`W` then drives backwards); rarely needed now |
| `P` | autopilot on/off |
| `C` or `1` ... `9` | next view / the view with that number (the buttons at the top left of the video: chase, cab, hood, top-down, then your own saved views) |
| `E` | open or close the view editor (the *Adjust view* button) |
| `V` | back to the saved (or default) version of the current view |
| `M` | mouse capture on/off (move the mouse to look, `Esc` to release) |
| `R` | new car (also fixes a stuck or flipped car) |

**Look around with the mouse.** Hold the left button on the video and drag, like
a video game: the chase and top-down cameras orbit the vehicle, the cab and hood cameras turn
your head. Scroll to zoom, double-click to reset. The *Camera* card on the right
has sliders for the same thing.

**Adjust and save your views.** *Adjust view* (or `E`) opens a panel over the video with sliders for
turn, tilt, zoom (chase and top-down), field of view, and, in the cab and hood views, the seat
position (forward/back, left/right, up/down). While it is open **your vehicle is held still**
(handbrake) and the other players keep driving; closing it lets you go. *Save* keeps your changes to
the current view (one of the four defaults), *Save as new view* adds a button of your own with a
name, and *Reset* goes back to the default (or to the last saved version of a view you made).
Views you made can be renamed and deleted. They are saved **in your browser, separately for each
vehicle** (a truck's cab is not a car's cab), so they come back every time you join from the same
browser, but they do not follow you to another computer.

**The dashboard** next to the video shows: the other players (speed, distance),
speed gauge with the speed limit, throttle / brake / steering, traffic light,
position, heading, road and lane, nearby cars, collisions (including which
player hit you), a rotating minimap with the other players on it (click it to
change range), and your video frame rate. **Name tags** float over the other
players' cars in your video.

**Starting a game: map, vehicle, drive.** When the viewer starts, nothing is loaded. The first
person to open the page picks a **map** (Town 01-05 and Town 10 HD, each with a short
description); loading takes a few seconds. Then every player types a name and picks a
**vehicle**: Tesla Model 3, Ford Mustang, Mercedes Sprinter van, ambulance, heavy truck
(European HGV) or fire truck. After you drive off, switch views with the buttons on the
video. The **cab** view is first person from the driver's seat, with the dashboard and
speedometer (the steering wheel in the model does not turn, but the vehicle steers). Big
vehicles get a wider chase and top-down camera automatically. You can switch vehicle later in
the *World* card. Players who join after the map is chosen skip the map step.

Weather and map (the *World* card) are **shared**: anyone can change them, for
everyone. **Changing the map restarts the game for all players and takes about
10-20 seconds**; every page says "Reconnecting ..." and rejoins by itself.

A car brakes by itself if its browser stops sending input for 2 seconds
(closed laptop, lost connection), so it never drives off alone. A player who
is gone for 60 seconds is removed and their slot freed.

### 3. Stop

`./watch.sh stop` (or `watch.bat stop`) from your PC, or on the server
`./stop_web.sh --all`. This removes the cars and frees the GPU. Without
`--all`, `./stop_web.sh` stops only the viewer and leaves CARLA running.

## Playing together (up to 3 players)

Every player opens the page and types a name; that's all. Each browser tab is
one player, so you can also try it alone with two tabs. When all slots are
taken, the page says the game is full.

**How a friend in another place reaches the server** (pick one):

1. **Their own SSH login on the server (simplest, safe).** They run the same
   tunnel on their PC with their own user name, then open http://localhost:8765:
   ```
   ssh -N -L 8765:127.0.0.1:8765 THEIR_USER@131.123.237.31
   ```
   If the server only accepts SSH from the campus network, they need the
   university VPN when off campus.
2. **Tailscale (no SSH account needed).** Invite them to your Tailscale network,
   then in `config.env` on the server set `WEB_BIND` to the server's Tailscale IP
   (`100.80.179.112`) and a `WEB_JOIN_CODE`, and restart the viewer. They open
   `http://100.80.179.112:8765` and type the code. You then use the same address
   (or tunnel with `-L 8765:100.80.179.112:8765`), because the viewer no longer
   listens on 127.0.0.1.

Don't set `WEB_BIND=0.0.0.0` on the campus network: anyone who can reach the
server could then drive (the join code is the only lock).

**Cost per player** (measured on the Quadro RTX 6000): an extra camera adds well
under 100 MB of VRAM (not measurable against CARLA's own ~7.7 GB), about half a CPU
core for the video, and ~1.1 MB/s of bandwidth for that player.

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
| `--map` | (map picker) | Town01-05, Town10HD (`_Opt` = lighter version). Giving it skips the map picker in the browser; `--map current` keeps whatever map CARLA already has |
| `--traffic` / `WEB_TRAFFIC` | 25 | NPC cars driving around |
| `--max-players` / `WEB_MAX_PLAYERS` | 3 | players at once (up to 6) |
| `--bind` / `WEB_BIND` | 127.0.0.1 | address the page listens on (see *Playing together*) |
| `WEB_JOIN_CODE` | empty | code players must type to join; empty = none |
| `--width` `--height` | 1024 x 576 | video size |
| `--quality` / `WEB_QUALITY` | 75 | JPEG quality 30-95 |
| `--fps` / `WEB_FPS` | 20 | frames per second |
| `--weather`, `--view` | ClearNoon, chase | starting weather, and the first camera of a new player |
| `WEB_PORT` | 8765 | port on the server; use the same number in the tunnel |

**Bandwidth:** the default stream is about 1.1 MB/s (~9 Mbit/s) per player. Lower
the size or quality if it stutters through the tunnel.

## What's in this folder

| File | Does |
|---|---|
| `start_web.sh` / `stop_web.sh` | start / stop the browser viewer (and CARLA if needed) |
| `status.sh` | what's running, ports, GPU, last log lines (`--test` also checks a camera) |
| `start_server.sh` / `stop_server.sh` | start / stop only CARLA (headless, in tmux) |
| `config.env` | all settings in one place |
| `web/carla_web.py` | the game server: players, their cars, cameras and video, NPC traffic, status |
| `web/dashboard.html` | the page itself (lobby, dashboard, mouse look, minimap, name tags); edit it and refresh |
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

- **One game at a time.** Up to `WEB_MAX_PLAYERS` people play in it; don't start a second viewer on another port (each would remove the other's cars).
- **If something else already uses port 8765** (or 8080, which another program on this server holds), change `WEB_PORT` in `config.env` and in your tunnel command.
- **By default the page is only reachable through an SSH tunnel** (it listens on 127.0.0.1). Don't change `--bind` to `0.0.0.0` unless the network is trusted.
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
| "The game is full" | All slots are taken. Someone closes their tab or presses *Leave*, or raise `WEB_MAX_PLAYERS`. |
| A friend's page won't load | Their tunnel isn't open, or (Tailscale) they're not on your tailnet / `WEB_BIND` isn't set. |
