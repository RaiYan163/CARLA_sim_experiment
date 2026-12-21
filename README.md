# CARLA_sim_experiment

CARLA 0.9.16 runs on the **server** (the Linux GPU PC, `131.123.237.31`). You play it
from the **client** (your Mac, or any PC) in a web browser: up to 3 players, each with
their own car, driving among NPC traffic.

```
 CLIENT (Mac)                                   SERVER (Linux GPU PC)
 browser -> http://localhost:8765 ==ssh tunnel==> web viewer --> CARLA (headless)
```

## 1. Server

Folder: `/mnt/sdb/raiyan_auto_cl/CARLA_sim_experiment/carla_remote`

```bash
./start_web.sh          # start CARLA + the game (waits until "Ready")
./status.sh             # is it running? GPU, ports, last log lines
./stop_web.sh --all     # stop everything and free the GPU
```

After pulling new code: `git pull && ./stop_web.sh && ./start_web.sh`.
Settings (players, traffic, video size) are in `carla_remote/config.env`.

## 2. Client

**Once:** set up a password-free login to the server.

```bash
ssh-keygen -t ed25519                  # press Return at every question
ssh-copy-id rashraf@131.123.237.31     # type your server password one last time
```

**Every time:** open the tunnel and leave this terminal open.

```bash
cd carla_remote/client
./watch.sh              # or ./watch.sh start   to also start the game on the server
```

It opens **http://localhost:8765** in your browser (reload if it says "can't connect").
Ctrl-C closes the tunnel; `./watch.sh stop` stops the game on the server.

## 3. Use it

1. Type your name and click **Join**. You get your own car.
2. Click the video once, then drive:

| Key | Does |
|---|---|
| `W` / `S` | accelerate / brake (hold `S` when stopped to reverse) |
| `A` / `D` | steer |
| `Space` | handbrake |
| `P` | autopilot |
| `1` `2` `3` | chase / hood / top-down camera |
| `R` | new car |
| mouse drag, scroll | look around, zoom (double-click resets) |

3. **More players:** each browser tab is one player. A friend elsewhere runs
   `ssh -N -L 8765:127.0.0.1:8765 THEIR_USER@131.123.237.31` and opens the same page.
4. The side panel shows the other players, speed, traffic light, collisions and a minimap.
   Weather and map are shared by everyone.

## Optional: your own Python scripts from a Mac

The `carla` Python package has no macOS build, so scripts run in Docker (Docker Desktop must be running):

```bash
cd carla_client
./tunnel.sh                    # terminal 1, keep open
./run.sh test                  # terminal 2: should end with PASS
./run.sh scripts/hello.py      # run your scripts like this, never with plain python
```

## More detail

- [carla_remote/README.md](carla_remote/README.md): server, game, options, remote players, troubleshooting
- [carla_client/README.md](carla_client/README.md): Docker Python client
