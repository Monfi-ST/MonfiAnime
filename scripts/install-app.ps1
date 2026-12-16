# Crea el acceso directo "MonfiAnime" (escritorio y menú Inicio): abre la app en una ventana
# propia de Edge/Chrome. La app y la IA no arrancan con Windows: solo al abrir este acceso.
# Uso: powershell -ExecutionPolicy Bypass -File scripts\install-app.ps1
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')

$browser = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $browser) { throw 'No encuentro Edge ni Chrome para abrir la app.' }

$profileDir = Join-Path $DataDir 'app-profile'
$appArgs = "--app=http://127.0.0.1:$Port/ --user-data-dir=`"$profileDir`" --window-size=1260,840 " +
        "--no-first-run --no-default-browser-check --disable-background-mode " +
        "--disable-features=msEdgeStartupBoost,Translate"
$icon = Join-Path $Repo 'app\web\monfi.ico'
$targets = @(
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'MonfiAnime.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Programs')) 'MonfiAnime.lnk')
)
$shell = New-Object -ComObject WScript.Shell
foreach ($path in $targets) {
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $browser
    $lnk.Arguments = $appArgs
    $lnk.WorkingDirectory = $Repo
    $lnk.IconLocation = "$icon,0"
    $lnk.Description = 'MonfiAnime: busca y abre anime en tu MPV con subtítulos en español'
    $lnk.Save()
    Write-Host "Acceso directo: $path"
}
Write-Host "Navegador: $browser"
