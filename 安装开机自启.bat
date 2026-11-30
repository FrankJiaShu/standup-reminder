@echo off
rem Copy start.vbs into the Startup folder (run once)
set "DEST=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\standup-reminder.vbs"
copy /Y "%~dp0start.vbs" "%DEST%" >nul
if errorlevel 1 (
    echo FAILED to install autostart.
) else (
    echo Autostart installed: %DEST%
)
pause
