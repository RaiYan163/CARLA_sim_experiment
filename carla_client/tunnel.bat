@echo off
REM Run this on YOUR Windows PC, not on the server. Needs Windows 10/11 (ssh is built in).
REM
REM   tunnel.bat           open the tunnel (CARLA must already be running on the server)
REM   tunnel.bat start     start CARLA on the server, then open the tunnel
REM   tunnel.bat stop      stop CARLA on the server
REM   tunnel.bat status    show the server's CARLA status
REM   tunnel.bat fetch     copy CARLA's example scripts from the server into .\PythonAPI
REM
REM Keep this window open while you use CARLA; Ctrl-C closes the tunnel
REM (CARLA keeps running on the server until you run "tunnel.bat stop").

set SERVER_USER=rashraf
REM Campus IP. If you use Tailscale, use 100.80.179.112 instead.
set SERVER_HOST=131.123.237.31
set SERVER_SSH_PORT=22
set REMOTE_DIR=/mnt/sdb/raiyan_auto_cl/CARLA_sim_experiment/carla_remote
set CARLA_ROOT=/mnt/sdb/raiyan_auto_cl/v0916

REM Must match config.env on the server. Keep the same numbers on both ends.
set RPC_PORT=2000
set STREAM_PORT=2001

if /I "%~1"=="start"  goto start
if /I "%~1"=="stop"   goto stop
if /I "%~1"=="status" goto status
if /I "%~1"=="fetch"  goto fetch
if not "%~1"==""      goto usage
goto tunnel

:start
ssh -p %SERVER_SSH_PORT% %SERVER_USER%@%SERVER_HOST% "%REMOTE_DIR%/start_server.sh"
if errorlevel 1 goto end
goto tunnel

:stop
ssh -p %SERVER_SSH_PORT% %SERVER_USER%@%SERVER_HOST% "%REMOTE_DIR%/stop_server.sh"
goto end

:status
ssh -p %SERVER_SSH_PORT% %SERVER_USER%@%SERVER_HOST% "%REMOTE_DIR%/status.sh"
goto end

:fetch
if not exist PythonAPI mkdir PythonAPI
scp -P %SERVER_SSH_PORT% -r %SERVER_USER%@%SERVER_HOST%:%CARLA_ROOT%/PythonAPI/examples %SERVER_USER%@%SERVER_HOST%:%CARLA_ROOT%/PythonAPI/carla PythonAPI\
if exist PythonAPI\carla\dist rmdir /S /Q PythonAPI\carla\dist
echo Examples copied to .\PythonAPI\examples
goto end

:tunnel
echo Opening tunnel: localhost:%RPC_PORT% and :%STREAM_PORT% on this PC -^> CARLA on %SERVER_HOST%
echo Connect your scripts to host 127.0.0.1, port %RPC_PORT%. Press Ctrl-C to close the tunnel.
ssh -N -p %SERVER_SSH_PORT% -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -L %RPC_PORT%:127.0.0.1:%RPC_PORT% -L %STREAM_PORT%:127.0.0.1:%STREAM_PORT% %SERVER_USER%@%SERVER_HOST%
goto end

:usage
echo Unknown command "%~1". Use: start ^| stop ^| status ^| fetch ^| (nothing)

:end
