# CARLA Python client on a Mac (via Docker)

The CARLA simulator runs on the server. The `carla` Python package has no macOS
build, so on an Apple Silicon Mac the client runs inside a small Linux (x86_64)
container. It needs no GPU; it only talks to the server through an SSH tunnel.

```
 Mac
 ├─ Docker container  (python 3.10 + carla==0.9.16, your scripts)
 │        │  host.docker.internal:2000/2001
 └─ ssh tunnel  (./tunnel.sh)  ==========>  server: CARLA on 127.0.0.1:2000/2001
```

## Use

Needs Docker Desktop running. Two terminals, both in this folder:

```bash
./tunnel.sh start        # terminal 1: starts CARLA on the server + opens the tunnel; keep it open
```
```bash
./run.sh test            # terminal 2: checks connection and camera streaming
./run.sh scripts/hello.py
./run.sh scripts/my_experiment.py --any args
./run.sh shell           # interactive shell inside the container
```

The first `./run.sh` builds the image (a minute or two). This folder is mounted
at `/work` in the container, so edit your scripts on the Mac as usual. Put them
in `scripts/`. In your code, connect with:

```python
import os, carla
client = carla.Client(os.environ["CARLA_HOST"], int(os.environ["CARLA_PORT"]))
```

`./tunnel.sh stop` stops CARLA on the server. If the viewer from `../carla_remote`
is running there, stop it first (or use only one of the two).

## Stop typing the server password (one-time setup)

Run these two commands once in any terminal on your Mac:

```bash
ssh-keygen -t ed25519          # press Return at every question
ssh-copy-id rashraf@131.123.237.31   # type your password this one time
```

After that, `./tunnel.sh` and `../carla_remote/client/watch.sh` log in without
asking for a password. Don't store the password in a file: SSH doesn't read it
from there, and keys are safer.

## Notes

- Both tunnel ports (2000 RPC and 2001 streaming) are forwarded; sensor data needs both.
- The emulated x86 container is slower than native, but the heavy work runs on the server.
- Server and client versions must match (both 0.9.16). `./run.sh test` warns if not.
- Windows/Linux PCs don't need Docker: `pip install -r requirements.txt` works there.
- The image itself lives in Docker's own storage, not in this folder.
  Remove it with `docker rmi carla-client:0.9.16`.
