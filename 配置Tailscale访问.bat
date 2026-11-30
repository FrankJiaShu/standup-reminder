@echo off
rem One-time config: mount reminder console on Tailscale HTTPS under /remind
rem Result: https://<机器名>.<你的tailnet>.ts.net/remind/  (root stays fundManager)
set "TSEXE=D:\openSource\Tailscale\tailscale.exe"
if not exist "%TSEXE%" set "TSEXE=tailscale"
"%TSEXE%" serve --bg --set-path=/remind http://127.0.0.1:8767
if errorlevel 1 (
    echo FAILED: make sure Tailscale is connected, then run again.
) else (
    echo Done. Open https://%COMPUTERNAME%.^<your-tailnet^>.ts.net/remind/ from any device in your tailnet.
    echo Mapping persists across reboots; fundManager root mapping is untouched.
)
pause
