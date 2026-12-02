@echo off
chcp 65001 > nul
echo =========================================================================
echo Borusan EnBW - Arka Plan E-Posta Zamanlayici Servisi (Daemon)
echo =========================================================================
echo Bu servis Streamlit kapali olsa dahi arka planda acik aksiyonlari tarar
echo ve planlanan tarih ve saatte hatirlatma e-postalarini zamaninda gonderir.
echo.
echo Servis calisiyor... (Durdurmak icin bu pencereyi kapatabilir veya Ctrl+C yapabilirsiniz)
echo.

python services/mail_scheduler_service.py --daemon --interval 60

pause
