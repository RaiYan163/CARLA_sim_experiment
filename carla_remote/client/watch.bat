@echo off
REM Run this on YOUR Windows PC: opens the SSH tunnel to the CARLA web viewer
REM on the server and opens the page in your browser. No Python or CARLA needed here.
REM
REM   watch.bat           open the tunnel + browser (viewer must be running on the server)
REM   watch.bat start     start CARLA + viewer on the server first, then do the above
REM   watch.bat stop      stop the viewer and CARLA on the server
REM
REM Ctrl-C closes the tunnel; the viewer keeps running on the server until "stop".

set SERVER_USER=rashraf
REM Campus IP. If you use Tailscale, use 100.80.179.112 instead.
set SERVER_HOST=131.123.237.31
set SERVER_SSH_PORT=22
REM Must match WEB_PORT in config.env on the server.
set WEB_PORT=8765
set REMOTE_DIR=/mnt/sdb/raiyan_auto_cl/CARLA_sim_experiment/carla_remote

if /I "%~1"=="stop" (
  ssh -p %SERVER_SSH_PORT% %SERVER_USER%@%SERVER_HOST% "%REMOTE_DIR%/stop_web.sh --all"
  goto end
)
if /I "%~1"=="start" (
  ssh -p %SERVER_SSH_PORT% %SERVER_USER%@%SERVER_HOST% "%REMOTE_DIR%/start_web.sh"
  if errorlevel 1 goto end
) else if not "%~1"=="" (
  echo Use: watch.bat [start^|stop]
  goto end
)

echo Tunnel: http://localhost:%WEB_PORT% on this PC -^> CARLA viewer on %SERVER_HOST%. Ctrl-C closes it.
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://localhost:%WEB_PORT%"
ssh -N -p %SERVER_SSH_PORT% -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -L %WEB_PORT%:127.0.0.1:%WEB_PORT% %SERVER_USER%@%SERVER_HOST%

:end
