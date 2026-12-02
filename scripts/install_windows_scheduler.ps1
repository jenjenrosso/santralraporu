<#
.SYNOPSIS
  Windows Server 2016 uzerinde EPIAS Seffaflik (saatlik :15) ve Open-Meteo (6 saatlik)
  otomatik veri cekme gorevlerini Windows Gorev Zamanlayiciya (Task Scheduler) kurar.

.DESCRIPTION
  Opsiyonel kurulumdur (uygulama ici tekil zamanlayici zaten varsayilan olarak aktiftir).
  Yonetici (Administrator) PowerShell oturumunda 1 kez calistirilabilir:
  - SantralRaporu_EpiasSaatlikSync : Her saat :15'te (00:15, 01:15, ..., 13:15, 14:15, ...)
  - SantralRaporu_OpenMeteoSync    : Her 6 saatte bir (00:20, 06:20, 12:20, 18:20)
#>

$ErrorActionPreference = "Stop"

$ProjectRoot   = Split-Path -Parent $PSScriptRoot
$PythonExe     = (Get-Command python).Source
$ScriptPath    = Join-Path $ProjectRoot "scripts\sync_external_data.py"
$EpiasTaskName = "SantralRaporu_EpiasSaatlikSync"
$MeteoTaskName = "SantralRaporu_OpenMeteoSync"

if (-not (Test-Path $ScriptPath)) {
    throw "Betik bulunamadi: $ScriptPath"
}

Write-Host "Proje Kok Dizini : $ProjectRoot"
Write-Host "Python Yolu      : $PythonExe"
Write-Host "Sync Betigi      : $ScriptPath"

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) `
    -MultipleInstances IgnoreNew

# 1) EPIAS Seffaflik — Her saat :15 (00:15, 01:15, ..., 23:15)
$EpiasAction = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "`"$ScriptPath`" --only-epias" `
    -WorkingDirectory $ProjectRoot

$EpiasTrigger = New-ScheduledTaskTrigger `
    -Once -At "00:15" `
    -RepetitionInterval (New-TimeSpan -Hours 1) `
    -RepetitionDuration ([TimeSpan]::MaxValue)

Register-ScheduledTask `
    -TaskName $EpiasTaskName `
    -Action $EpiasAction `
    -Trigger $EpiasTrigger `
    -Settings $Settings `
    -Description "Santral Raporu: EPIAS Seffaflik uretim verilerini her saat :15'te otomatik gunceller." `
    -Force | Out-Null

# 2) Open-Meteo ERA5 — Her 6 saatte bir (00:20, 06:20, 12:20, 18:20)
$MeteoAction = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "`"$ScriptPath`" --only-meteo" `
    -WorkingDirectory $ProjectRoot

$MeteoTriggers = @(
    (New-ScheduledTaskTrigger -Daily -At "00:20"),
    (New-ScheduledTaskTrigger -Daily -At "06:20"),
    (New-ScheduledTaskTrigger -Daily -At "12:20"),
    (New-ScheduledTaskTrigger -Daily -At "18:20")
)

Register-ScheduledTask `
    -TaskName $MeteoTaskName `
    -Action $MeteoAction `
    -Trigger $MeteoTriggers `
    -Settings $Settings `
    -Description "Santral Raporu: Open-Meteo ERA5 meteoroloji verilerini 6 saatte bir otomatik gunceller." `
    -Force | Out-Null

Write-Host ""
Write-Host "BASARILI: Gorevler Windows Gorev Zamanlayiciya kuruldu:" -ForegroundColor Green
Write-Host "  - $EpiasTaskName : Her saat :15 (00:15, 01:15, ..., 23:15)"
Write-Host "  - $MeteoTaskName : 6 saatte bir (00:20, 06:20, 12:20, 18:20)"
