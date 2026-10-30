@echo off
rem restore-vram.bat -- run as Administrator
rem Restores GameViewer auto-start and re-enables virtual display adapters.
setlocal
net session >nul 2>&1
if errorlevel 1 ( echo [ERROR] Run as administrator & pause & exit /b 1 )
sc config GameViewerService start= auto
sc start GameViewerService
for /f "tokens=*" %%i in ('powershell -NoProfile -Command "Get-PnpDevice -Class Display ^| Where-Object { $_.FriendlyName -match 'MuMu^|GameViewer' } ^| ForEach-Object { $_.InstanceId }"') do (
  pnputil /enable-device "%%i" 2>nul
)
powershell -NoProfile -Command "Get-PnpDevice -Class Display | ForEach-Object { Write-Output ($_.FriendlyName + ' | ' + $_.Status) }"
pause
endlocal
