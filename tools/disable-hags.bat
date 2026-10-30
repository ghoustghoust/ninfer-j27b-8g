@echo off
rem disable-hags.bat -- run as Administrator
rem Turns OFF Windows "Hardware-accelerated GPU scheduling" (HAGS).
rem Purpose: fix driver 621.01 reporting cudaMemGetInfo free=0.
rem A reboot is required. Revert with enable-hags.bat
setlocal
net session >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Right-click this file -^> Run as administrator
  pause
  exit /b 1
)

echo Current setting:
reg query "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v HwSchMode 2>nul
echo.
echo Setting HwSchMode = 1 (HAGS OFF) ...
reg add "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v HwSchMode /t REG_DWORD /d 1 /f
echo.
echo After change:
reg query "HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers" /v HwSchMode 2>nul
echo.
echo ============================================
echo  DONE. Now REBOOT the PC.
echo  After reboot: run j27b control panel, start engine.
echo  If it still says "only 0 bytes", run tools\enable-hags.bat
echo  to restore, then we try the DLL shim approach.
echo ============================================
pause
endlocal
