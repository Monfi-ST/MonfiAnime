# Funciones compartidas por los scripts de MonfiAnime.

$Repo = Split-Path -Parent $PSScriptRoot
$TaskName = 'MonfiAnime'
$Pythonw = Join-Path $Repo '.venv\Scripts\pythonw.exe'
$DataDir = Join-Path $Repo 'data'
$LogFile = Join-Path $Repo 'logs\addon.log'
$Port = 7000
$StartupLnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'MonfiAnime.lnk'
# En el menú Inicio (no en el escritorio): la app ya tiene «Reiniciar» en Opciones.
$RestartLnk = Join-Path ([Environment]::GetFolderPath('Programs')) 'Reiniciar MonfiAnime.lnk'
$OldRestartLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Reiniciar MonfiAnime.lnk'

function Test-MonfiProcess([int]$ProcessId) {
    # Solo procesos python cuya línea de comandos sea la nuestra (-m app / -m app.supervisor).
    $p = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    return $p -and $p.Name -like 'python*' -and $p.CommandLine -match '-m app(\.supervisor)?(\s|$)'
}

function Stop-MonfiAnime {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    }
    # El supervisor primero, para que no relance el servidor.
    foreach ($name in 'supervisor.pid', 'server.pid') {
        $file = Join-Path $DataDir $name
        if (Test-Path $file) {
            $procId = [int](Get-Content $file -Raw)
            if (Test-MonfiProcess $procId) { Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue }
            Remove-Item $file -ErrorAction SilentlyContinue
        }
    }
    # Por si quedó una instancia sin PID (p.ej. arrancada a mano) escuchando en el puerto.
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
        if (Test-MonfiProcess $_.OwningProcess) { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    }
}

function Start-MonfiAnime {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Start-ScheduledTask -TaskName $TaskName
    } else {
        Start-Process -FilePath $Pythonw -ArgumentList '-m', 'app.supervisor' -WorkingDirectory $Repo
    }
}

function Wait-MonfiHealth([int]$Seconds = 60) {  # con la máquina cargada el arranque ha llegado a 14 s
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2
            if ($r.status -eq 'ok') { return $true }
        } catch {}
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function New-Shortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$Description) {
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($Path)
    $lnk.TargetPath = $Target
    $lnk.Arguments = $Arguments
    $lnk.WorkingDirectory = $Repo
    $lnk.Description = $Description
    $lnk.WindowStyle = 7  # minimizada
    $lnk.Save()
}
