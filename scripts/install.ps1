# Instalador de MonfiAnime (para tu PC o el de un amigo). Lo lanza "Instalar MonfiAnime.bat".
# Copia el programa a %USERPROFILE%\MonfiAnime, instala Python, ffmpeg y alass si faltan,
# deja el servidor arrancando con Windows (lo necesita Stremio), crea el acceso directo de la
# app y la abre: el asistente de la app pide las cuentas (Real-Debrid...), instala MPV y la IA.
$ErrorActionPreference = 'Continue'
$Src = Split-Path -Parent $PSScriptRoot
$Target = Join-Path $HOME 'MonfiAnime'
$Log = Join-Path $env:TEMP 'MonfiAnime-install.log'
Start-Transcript -Path $Log -Force | Out-Null

function Step($m) { Write-Host "`n=== $m ===" -ForegroundColor Magenta }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
        [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Test-Py($exe, $pre) {
    try { return ((& $exe @pre -c "import sys;print(sys.version_info>=(3,11))" 2>$null) -eq 'True') }
    catch { return $false }
}
$W = @('--accept-package-agreements', '--accept-source-agreements', '--silent', '--disable-interactivity')
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'  # sin esto Invoke-WebRequest descarga muy lento

# winget viene con "App Installer" (Windows 10 1809+ y 11), pero en algunos PCs no está
# registrado: se intenta registrar; si no hay forma, se descarga cada cosa directamente.
function Get-Winget {
    if (Get-Command winget -ErrorAction SilentlyContinue) { return $true }
    try { Add-AppxPackage -RegisterByFamilyName -MainPackage Microsoft.DesktopAppInstaller_8wekyb3d8bbwe -ErrorAction Stop } catch { }
    Refresh-Path
    $env:Path += ';' + (Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps')
    return [bool](Get-Command winget -ErrorAction SilentlyContinue)
}
function Get-File($url, $out) {
    Write-Host "Descargando $url"
    Invoke-WebRequest $url -OutFile $out -UseBasicParsing
}
$ok = $true
try {
    Write-Host 'MONFI ANIME - instalador' -ForegroundColor Magenta

    Step '1/7 Copiando el programa'
    $srcFull = (Resolve-Path $Src).Path.TrimEnd('\')
    if ($srcFull -ne $Target) {
        New-Item -ItemType Directory -Force $Target | Out-Null
        robocopy $srcFull $Target /E /NFL /NDL /NJH /NJS /NP /XD .venv data logs tools portable .git __pycache__ .pytest_cache .ruff_cache /XF .env | Out-Null
        Write-Host "Copiado en $Target"
    } else { Write-Host "Ya está en $Target" }
    Set-Location $Target
    $envFile = Join-Path $Target '.env'
    if (-not (Test-Path $envFile)) { Set-Content -Path $envFile -Value '' -Encoding ascii }

    # Carpeta 'portable' (la crea "Preparar para otro PC.bat"): tu MPV, opciones, historial y claves.
    $portable = Join-Path $srcFull 'portable'
    if (Test-Path $portable) {
        Write-Host 'Copiando tu configuracion (portable)...'
        $pd = Join-Path $portable 'data'
        if (Test-Path $pd) { New-Item -ItemType Directory -Force (Join-Path $Target 'data') | Out-Null; Copy-Item (Join-Path $pd '*') (Join-Path $Target 'data') -Force }
        $pe = Join-Path $portable '.env'
        if ((Test-Path $pe) -and -not (Get-Content $envFile -Raw)) { Copy-Item $pe $envFile -Force }
        $pm = Join-Path $portable 'mpv\mpv.exe'
        if (Test-Path $pm) {
            $tm = Join-Path $Target 'tools\mpv'
            robocopy (Split-Path $pm) $tm /E /NFL /NDL /NJH /NJS /NP | Out-Null
            $text = Get-Content $envFile -Raw
            $line = "MPV_PATH=$(Join-Path $tm 'mpv.exe')"
            if ($text -match '(?m)^MPV_PATH=') { Set-Content -Path $envFile -Value ($text -replace '(?m)^MPV_PATH=.*$', $line) -Encoding utf8 -NoNewline }
            else { Add-Content -Path $envFile -Value $line -Encoding utf8 }
            Write-Host "MPV copiado en $tm"
        }
    }

    Step '2/7 Python'
    Refresh-Path
    $PyExe = $null; $PyPre = @()
    foreach ($c in @(@('py', @('-3')), @('python', @()))) {
        if ((Get-Command $c[0] -ErrorAction SilentlyContinue) -and (Test-Py $c[0] $c[1])) { $PyExe = $c[0]; $PyPre = $c[1]; break }
    }
    if (-not $PyExe) {
        Write-Host 'Instalando Python 3.12...'
        if (Get-Winget) {
            winget install -e --id Python.Python.3.12 --scope user @W
        } else {
            Write-Host 'Este PC no tiene winget: lo descargo de python.org.'
            $pyInst = Join-Path $env:TEMP 'python-3.12.10-amd64.exe'
            Get-File 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' $pyInst
            Start-Process $pyInst -ArgumentList '/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_test=0' -Wait
        }
        Refresh-Path
        $cand = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
        if (Test-Path $cand) { $PyExe = $cand }
    }
    if (-not $PyExe) { throw 'No he podido instalar Python 3.11 o superior.' }

    Step '3/7 Dependencias'
    $VPy = Join-Path $Target '.venv\Scripts\python.exe'
    if (-not (Test-Path $VPy)) { & $PyExe @PyPre -m venv .venv }
    & $VPy -m pip install --upgrade pip -q --disable-pip-version-check
    $reqs = Join-Path $env:TEMP 'monfi-reqs.txt'
    & $VPy -c "import tomllib;d=tomllib.load(open('pyproject.toml','rb'))['project'];print('\n'.join(d['dependencies']))" | Set-Content $reqs -Encoding ascii
    & $VPy -m pip install -r $reqs -q --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw 'Falló la instalación de dependencias.' }

    Step '4/7 ffmpeg'
    Refresh-Path
    $ffDir = Join-Path $Target 'tools\ffmpeg'
    $ff = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if (-not $ff -and -not (Test-Path $ffDir)) {
        if (Get-Winget) { winget install -e --id Gyan.FFmpeg @W; Refresh-Path }
        $ff = Get-Command ffmpeg -ErrorAction SilentlyContinue
        $inWinget = Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages') -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $ff -and -not $inWinget) {
            Write-Host 'Descargo ffmpeg (gyan.dev)...'
            $zip = Join-Path $env:TEMP 'ffmpeg-release-essentials.zip'
            Get-File 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' $zip
            Expand-Archive $zip $ffDir -Force
            Remove-Item $zip -ErrorAction SilentlyContinue
        }
    }
    if ($ff) { $ffPath = $ff.Source }
    else {
        $found = @((Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'), $ffDir) | Where-Object { Test-Path $_ } |
            ForEach-Object { Get-ChildItem $_ -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue } | Select-Object -First 1
        if ($found) { $ffPath = $found.FullName } else { throw 'No encuentro ffmpeg.' }
    }
    $fpPath = Join-Path (Split-Path $ffPath) 'ffprobe.exe'
    $text = Get-Content $envFile -Raw
    if ($text -notmatch '(?m)^FFMPEG_PATH=') {
        Add-Content -Path $envFile -Value "FFMPEG_PATH=$ffPath`r`nFFPROBE_PATH=$fpPath" -Encoding utf8
    }

    Step '5/7 alass (sincronizar subtítulos)'
    powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Target 'scripts\install-subtools.ps1')

    Step '6/7 Arranque con Windows (servidor ligero)'
    powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Target 'scripts\install-autostart.ps1')
    $up = $false
    for ($i = 0; $i -lt 30 -and -not $up; $i++) {
        try { Invoke-RestMethod 'http://127.0.0.1:7000/health' -TimeoutSec 2 | Out-Null; $up = $true } catch { Start-Sleep 2 }
    }
    if (-not $up) { $ok = $false; Write-Warning 'El servidor no responde (mira logs\addon.log).' }

    Step '7/7 Acceso directo de la app'
    powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Target 'scripts\install-app.ps1')
} catch {
    $ok = $false
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
}
if ($ok) {
    Write-Host "`nLISTO. Se abre MonfiAnime: termina la configuración en su asistente." -ForegroundColor Green
    $lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'MonfiAnime.lnk'
    if (Test-Path $lnk) { Start-Process $lnk }
} else {
    Write-Host "`nAlgo ha fallado. El registro está en $Log" -ForegroundColor Yellow
}
Stop-Transcript | Out-Null
