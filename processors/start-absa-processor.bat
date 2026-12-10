@echo off
pushd "%~dp0"
:: Config
set KAFKA_BOOTSTRAP=tailscale-proxy:20001,192.168.0.100:20000
set KAFKA_IN_TOPIC=nli-out-absa-in
set KAFKA_OUT_TOPIC=absa-out
set KAFKA_GROUP_ID=absa-processor

echo Starting ABSA Processor...

:: Network Check
echo Checking Tailscale connection...
".\python_env\python.exe" -c "import socket; socket.create_connection(('tailscale-proxy', 20001), timeout=2).close()" > nul 2>&1
if %errorlevel% == 0 (
    echo Connection Type: Tailscale
    set KAFKA_BOOTSTRAP=tailscale-proxy:20001
    goto :network_ok
)

echo Checking Local LAN connection...
".\python_env\python.exe" -c "import socket; socket.create_connection(('192.168.0.100', 20000), timeout=2).close()" > nul 2>&1
if %errorlevel% == 0 (
    echo Connection Type: Local LAN
    set KAFKA_BOOTSTRAP=192.168.0.100:20000
    goto :network_ok
)

echo Connection Failed: Neither Tailscale nor Local LAN is reachable on Kafka ports.
pause
popd
exit /b 1

:network_ok

:: Execute with local python
".\python_env\python.exe" "absa-processor.py"

pause
popd