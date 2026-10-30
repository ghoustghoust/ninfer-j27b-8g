@echo off
rem enable-hags.bat -- run as Administrator. Restores HAGS (HwSchMode=2).
setlocal
net session >nul 2>&1
if errorlevel 1 ( echo [ERROR] Run as administrator & pause & exit /b 1 )
reg add "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v HwSchMode /t REG_DWORD /d 2 /f
reg query "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v HwSchMode
echo HAGS restored (2). Reboot to apply.
pause
endlocal
