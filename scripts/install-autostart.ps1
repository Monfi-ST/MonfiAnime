# Instala el arranque automático de MonfiAnime al iniciar sesión.
# Uso: powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')

if (-not (Test-Path $Pythonw)) {
    throw "No encuentro $Pythonw. Crea antes el entorno virtual (.venv)."
}

$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $Pythonw -Argument '-m app.supervisor' -WorkingDirectory $Repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
# Portátil: arrancar y seguir con batería; sin límite de tiempo (por defecto Windows la mata a las 72 h).
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Stop-MonfiAnime
try {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -Principal $principal -Description 'MonfiAnime: addon de Stremio (Nyaa -> Real-Debrid)' -Force | Out-Null
    Remove-Item $StartupLnk -ErrorAction SilentlyContinue
    $s = (Get-ScheduledTask -TaskName $TaskName).Settings
    Write-Host "Tarea programada '$TaskName' registrada para $user."
    Write-Host ("  Arrancar con batería: {0} | Detener al pasar a batería: {1} | Límite de tiempo: {2}" -f `
        (-not $s.DisallowStartIfOnBatteries), $s.StopIfGoingOnBatteries, $s.ExecutionTimeLimit)
} catch {
    Write-Warning "No se pudo registrar la tarea programada: $($_.Exception.Message)"
    Write-Warning 'Uso la carpeta de Inicio como alternativa.'
    New-Shortcut $StartupLnk $Pythonw '-m app.supervisor' 'MonfiAnime'
}

New-Shortcut $RestartLnk 'powershell.exe' `
    "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Repo\scripts\restart.ps1`" -Popup" `
    'Reinicia MonfiAnime (tras cambios de código)'
Write-Host "Acceso directo creado: $RestartLnk"

Start-MonfiAnime
if (Wait-MonfiHealth) {
    Write-Host 'MonfiAnime arrancado: http://127.0.0.1:7000/manifest.json'
} else {
    Write-Warning "MonfiAnime no responde. Revisa $LogFile y $Repo\logs\supervisor.log"
}
