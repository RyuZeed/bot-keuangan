# Pasang jadwal otomatis di Windows Task Scheduler untuk kirim profit Itemku harian ke Bot VPS.
# Jalankan di PowerShell:
#   powershell -ExecutionPolicy Bypass -File .\pc_sync\install-task.ps1

$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $PSScriptRoot
$EnvFile = Join-Path $PSScriptRoot ".env.pc"
$ScriptPath = Join-Path $PSScriptRoot "sync_itemku_profit.py"
$LogFile = Join-Path $PSScriptRoot "sync.log"

$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { (Get-Command python).Source }

if (-not (Test-Path $EnvFile)) {
    Write-Error "File $EnvFile belum ada! Salin dulu dari pc_sync\.env.pc.example dan isi VPS_SYNC_URL + SYNC_API_SECRET."
    exit 1
}

$TaskName = "BotKeuangan-SyncItemkuProfit"
$CmdArgs = "/c `"`"$PythonExe`" `"$ScriptPath`" >> `"$LogFile`" 2>&1`""

$Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $CmdArgs -WorkingDirectory $ProjectDir
$TriggerDaily = New-ScheduledTaskTrigger -Daily -At "00:05"
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5)

# Coba pasang trigger harian + saat login user ini; bila -AtLogOn ditolak tanpa Admin,
# fallback ke trigger harian (StartWhenAvailable tetap menjalankan bila PC sempat mati).
try {
    $TriggerLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $TriggerLogon.Delay = "PT2M"
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger @($TriggerDaily, $TriggerLogon) `
        -Principal $Principal `
        -Settings $Settings `
        -Description "Baca profit harian Itemku (PS99 + Blade Ball) dari dashboard lokal lalu kirim ke Bot Keuangan di VPS." `
        -Force | Out-Null
    $TriggerInfo = "tiap jam 00:05 WIB + 2 menit setelah login Windows"
} catch {
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger $TriggerDaily `
        -Principal $Principal `
        -Settings $Settings `
        -Description "Baca profit harian Itemku (PS99 + Blade Ball) dari dashboard lokal lalu kirim ke Bot Keuangan di VPS." `
        -Force | Out-Null
    $TriggerInfo = "tiap jam 00:05 WIB (otomatis menyusul saat PC menyala bila sempat mati)"
}

Write-Host "OK! Jadwal '$TaskName' terpasang."
Write-Host "- Jalan otomatis: $TriggerInfo."
Write-Host "- Log tersimpan di: $LogFile"
Write-Host "Untuk tes langsung sekarang, jalankan: Start-ScheduledTask -TaskName '$TaskName'"
