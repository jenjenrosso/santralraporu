@echo off
chcp 65001 >nul
setlocal

REM =========================================================================
REM Santral Raporu - Sunucu Guncelleme (git pull) ve Yeniden Baslatma Betigi
REM Kullanim: Yonetici (Run as administrator) olarak calistirin.
REM =========================================================================
cd /d "%~dp0\.."

echo ============================================================
echo  1/4 - GitHub'dan son guncellemeler cekiliyor (git pull)...
echo ============================================================
git pull
echo.

echo ============================================================
echo  2/4 - Arka plan gorevi durduruluyor...
echo ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -Command "Stop-ScheduledTask -TaskName 'SantralRaporu_WebServer' -ErrorAction SilentlyContinue"
echo.

echo ============================================================
echo  3/4 - 8501 portundaki eski surecler temizleniyor...
echo ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-NetTCPConnection -LocalPort 8501 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul
echo.

echo ============================================================
echo  4/4 - Sunucu arka planda yeniden baslatiliyor...
echo ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-ScheduledTask -TaskName 'SantralRaporu_WebServer'"
timeout /t 6 /nobreak >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command "$c = Get-NetTCPConnection -LocalPort 8501 -State Listen -ErrorAction SilentlyContinue; if ($c) { Write-Host '[BASARILI] Uygulama 8501 portunda yayinda!' -ForegroundColor Green } else { Write-Host '[BILGI] Gorev baslatildi, uygulamanin acilmasi 5-10 sn daha surebilir.' -ForegroundColor Yellow }"

echo.
pause
