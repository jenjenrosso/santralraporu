@echo off
chcp 65001 >nul
echo ============================================================
echo   Santral Raporu — GitHub'dan Guncelle ve Yeniden Baslat
echo   (Yalnizca Port 8501 - 8090/8502/8503 etkilenmez)
echo ============================================================
echo.

cd /d "%~dp0.."

echo [1/4] SantralRaporu_App durduruluyor ve Port 8501 temizleniyor...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Stop-ScheduledTask -TaskName 'SantralRaporu_App' -ErrorAction SilentlyContinue; " ^
  "Get-NetTCPConnection -LocalPort 8501 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul

echo [2/4] GitHub (origin/master) son kod cekiliyor...
git fetch origin
git reset --hard origin/master

echo [3/4] SantralRaporu_App yeniden baslatiliyor...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "if (Get-ScheduledTask -TaskName 'SantralRaporu_App' -ErrorAction SilentlyContinue) { Start-ScheduledTask -TaskName 'SantralRaporu_App' } else { & '.\scripts\install_server_autostart.ps1' -StartNow }"

echo [4/4] 5 saniye bekleniyor ve Port 8501 kontrol ediliyor...
timeout /t 5 /nobreak >nul
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8501 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalAddress, LocalPort, OwningProcess | Format-Table -AutoSize"
echo.
echo [TAMAM] http://10.10.63.40:8501 hazir!
pause
