<#
.SYNOPSIS
    Santral Raporu Uygulaması için Windows Server Kalıcı Otomatik Başlatma Kurulumu.
.DESCRIPTION
    Canlı Windows sunucusunda Yönetici (Administrator) PowerShell üzerinden 1 kez çalıştırılır.
    Sunucu açılışında (auto-restart dahil, kullanıcı oturum açmasını beklemeden)
    `run_app.py` (4 saatlik tahmin daemon'ı + Streamlit) sürecini süresiz olarak başlatır.
#>

[CmdletBinding()]
param(
    [string]$TaskName = "SantralRaporu_App",
    [switch]$StartNow
)

$ErrorActionPreference = "Stop"

# 1. Yönetici yetkisi kontrolü
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Error "Bu script sunucuda 'Yönetici olarak çalıştır' (Administrator) yetkisiyle çalıştırılmalıdır."
    exit 1
}

# 2. Proje kök klasörünü tespit et
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RunAppPath = Join-Path $ProjectRoot "run_app.py"
if (-not (Test-Path $RunAppPath)) {
    Write-Error "run_app.py bulunamadı: $RunAppPath"
    exit 1
}

# 3. Python yürütülebilir dosyasını tespit et
$PythonExe = $null
foreach ($venvCandidate in @(
    (Join-Path $ProjectRoot ".venv\Scripts\python.exe"),
    (Join-Path $ProjectRoot "venv\Scripts\python.exe")
)) {
    if (Test-Path $venvCandidate) {
        $PythonExe = $venvCandidate
        break
    }
}
if (-not $PythonExe) {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd -and $pyCmd.Source) {
        $PythonExe = $pyCmd.Source
    }
}
if (-not $PythonExe -or -not (Test-Path $PythonExe)) {
    Write-Error "Sunucuda python.exe bulunamadı. Lütfen Python'u PATH'e ekleyin veya .venv oluşturun."
    exit 1
}

Write-Host "Proje Klasörü : $ProjectRoot" -ForegroundColor Cyan
Write-Host "Python Yolu   : $PythonExe" -ForegroundColor Cyan
Write-Host "Görev Adı     : $TaskName" -ForegroundColor Cyan

# 4. Görev Eylemi, Tetikleyicisi, Yetkisi ve Süresiz Çalışma Ayarları
$Action = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "run_app.py" `
    -WorkingDirectory $ProjectRoot

$Trigger = New-ScheduledTaskTrigger -AtStartup

$Principal = New-ScheduledTaskPrincipal `
    -UserId "SYSTEM" `
    -LogonType ServiceAccount `
    -RunLevel Highest

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnDemand `
    -StartWhenAvailable `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Principal $Principal `
    -Settings $Settings `
    -Description "Santral Raporu (Streamlit + 4 Saatlik Sabit Tahmin Snapshot Daemon) — Süresiz Otomatik Başlatma" `
    -Force | Out-Null

Write-Host "`n[OK] '$TaskName' görevi süresiz çalışma (ExecutionTimeLimit=PT0S) ve auto-restart desteğiyle kaydedildi." -ForegroundColor Green

if ($StartNow) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "[OK] Görev şimdi başlatıldı." -ForegroundColor Green
}

Write-Host "`nDoğrulama Özeti:" -ForegroundColor Yellow
schtasks /Query /TN $TaskName /V /FO LIST | Select-String -Pattern "TaskName|Status|Next Run Time|Task To Run|Start In|Run As User|Stop Task|Schedule Type"
