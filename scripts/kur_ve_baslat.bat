@echo off
chcp 65001 >nul
echo ============================================================
echo   Santral Raporu — Sunucu Kurulum ve Kalici Baslatma
echo   (Yalnizca Port 8501 - diger uygulamalara dokunulmaz)
echo ============================================================
echo.

cd /d "%~dp0.."

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Stop-ScheduledTask -TaskName 'SantralRaporu_WebServer' -ErrorAction SilentlyContinue; " ^
  "Disable-ScheduledTask -TaskName 'SantralRaporu_WebServer' -ErrorAction SilentlyContinue; " ^
  "Stop-ScheduledTask -TaskName 'SantralRaporu_App' -ErrorAction SilentlyContinue; " ^
  "Get-NetTCPConnection -LocalPort 8501 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }; " ^
  "Start-Sleep -Seconds 2; " ^
  "& '.\scripts\install_server_autostart.ps1' -StartNow"

echo.
echo [BILGI] 5 saniye bekleniyor ve Port 8501 kontrol ediliyor...
timeout /t 5 /nobreak >nul
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8501 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalAddress, LocalPort, OwningProcess | Format-Table -AutoSize"
echo.
pause
