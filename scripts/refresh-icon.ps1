# Pone el icono actual en los accesos directos de MonfiAnime que ya existan (escritorio, menú
# Inicio y barra de tareas). Lo lanza el servidor una vez cuando cambia el logo; no crea ninguno.
. (Join-Path $PSScriptRoot '_common.ps1')
$icon = (Join-Path $Repo 'app\web\app.ico') + ',0'
$pinned = Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned'
$dirs = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'),
    (Join-Path $pinned 'TaskBar'), (Join-Path $pinned 'StartMenu')) | Where-Object { $_ -and (Test-Path $_) }
$shell = New-Object -ComObject WScript.Shell
foreach ($f in Get-ChildItem $dirs -Filter *.lnk -ErrorAction SilentlyContinue) {
    try {
        $lnk = $shell.CreateShortcut($f.FullName)
        if ($lnk.Arguments -notlike "*--app=http://127.0.0.1:$Port*") { continue }
        if ($lnk.IconLocation -eq $icon) { continue }
        $lnk.IconLocation = $icon
        $lnk.Save()
        Write-Output "Icono nuevo: $($f.FullName)"
    } catch { Write-Output "Sin cambiar: $($f.FullName): $_" }
}
& "$env:SystemRoot\System32\ie4uinit.exe" -show  # que Windows vuelva a leer los iconos
