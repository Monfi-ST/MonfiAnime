# Quita el arranque automático de MonfiAnime y lo detiene.
# Uso: powershell -ExecutionPolicy Bypass -File scripts\uninstall-autostart.ps1
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')

Stop-MonfiAnime
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Tarea programada '$TaskName' eliminada."
}
foreach ($lnk in $StartupLnk, $RestartLnk, $OldRestartLnk) {
    if (Test-Path $lnk) {
        Remove-Item $lnk
        Write-Host "Eliminado: $lnk"
    }
}
Write-Host 'MonfiAnime detenido y desinstalado del arranque.'
