@echo off
chcp 65001 >nul
setlocal

REM =========================================================================
REM Santral Raporu - Windows Server 2016 Baslatma Betigi
REM =========================================================================
cd /d "%~dp0\.."

set SERVER_MODE=true
set ALLOW_LOCAL_SSO=false
set DISABLE_OUTLOOK_COM=true
set AUTO_SYNC_ENABLED=true
if "%AUTO_SYNC_EPIAS_MINUTE%"=="" set AUTO_SYNC_EPIAS_MINUTE=15
if "%AUTO_SYNC_METEO_INTERVAL_HOURS%"=="" set AUTO_SYNC_METEO_INTERVAL_HOURS=6
if "%MAX_SESSION_RAM_MB%"=="" set MAX_SESSION_RAM_MB=768

if not exist "logs" mkdir "logs"

:LOOP
echo [%date% %time%] Santral Raporu sunucusu baslatiliyor (Port: 8501, RAM Limit: %MAX_SESSION_RAM_MB% MB)...
python -m streamlit run app.py ^
    --server.address 0.0.0.0 ^
    --server.port 8501 ^
    --server.headless true ^
    --browser.gatherUsageStats false ^
    --server.maxUploadSize 200 >> logs\server_stdout.log 2>&1

echo [%date% %time%] Streamlit sureci kapandi (Exit: %errorlevel%). 5 saniye sonra yeniden baslatilacak...
timeout /t 5 /nobreak >nul
goto LOOP
