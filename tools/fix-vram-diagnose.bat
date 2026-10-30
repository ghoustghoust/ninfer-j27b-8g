@echo off
rem fix-vram-diagnose.bat -- run as Administrator
rem Stops GameViewer streaming service (was holding GPU memory) and disables
rem MuMu / GameViewer virtual display adapters.
rem Revert with restore-vram.bat
setlocal
net session >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Right-click this file -^> Run as administrator
  pause
  exit /b 1
)

echo [1/4] Stopping GameViewer service ...
sc stop GameViewerService
taskkill /IM GameViewerServer.exe /F >nul 2>&1
taskkill /IM GameViewerService.exe /F >nul 2>&1

echo [2/4] Setting GameViewerService to manual start ...
sc config GameViewerService start= demand

echo [3/4] Disabling virtual display adapters ...
for /f "tokens=*" %%i in ('powershell -NoProfile -Command "Get-PnpDevice -Class Display ^| Where-Object { $_.FriendlyName -match 'MuMu^|GameViewer' } ^| ForEach-Object { $_.InstanceId }"') do (
  pnputil /disable-device "%%i" 2>nul
)

echo [4/4] Result:
echo --- GPU memory ---
nvidia-smi --query-gpu=memory.used,memory.free --format=csv,noheader
echo --- Remaining GameViewer processes ---
tasklist /FI "IMAGENAME eq GameViewer*" 2>nul | findstr /i gameviewer || echo   (none)
echo.
echo DONE.
pause
endlocal
