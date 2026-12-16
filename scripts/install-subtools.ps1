# Instala/verifica las herramientas de subtítulos: alass (en tools\) y ffmpeg/ffprobe (PATH).
# Uso: powershell -ExecutionPolicy Bypass -File scripts\install-subtools.ps1
$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
$Tools = Join-Path $Repo 'tools'
$Alass = Join-Path $Tools 'alass.exe'
$AlassUrl = 'https://github.com/kaegi/alass/releases/download/v2.0.0/alass-windows64.zip'

if (-not (Test-Path $Alass)) {
    New-Item -ItemType Directory -Force $Tools | Out-Null
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('alass-' + [guid]::NewGuid())
    New-Item -ItemType Directory $tmp | Out-Null
    try {
        $zip = Join-Path $tmp 'alass.zip'
        Write-Host "Descargando alass v2.0.0..."
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest $AlassUrl -OutFile $zip -UseBasicParsing
        Expand-Archive $zip -DestinationPath $tmp
        $exe = Get-ChildItem $tmp -Recurse -Filter 'alass-cli.exe' | Select-Object -First 1
        if (-not $exe) { $exe = Get-ChildItem $tmp -Recurse -Filter 'alass*.exe' | Select-Object -First 1 }
        Copy-Item $exe.FullName $Alass
    } finally {
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

$ok = $true
foreach ($t in @(@('alass', $Alass), @('ffmpeg', 'ffmpeg'), @('ffprobe', 'ffprobe'))) {
    $cmd = Get-Command $t[1] -ErrorAction SilentlyContinue
    if ($cmd) { Write-Host ("OK  {0}: {1}" -f $t[0], $cmd.Source) }
    else { Write-Host ("FALTA {0}" -f $t[0]); $ok = $false }
}
if (-not $ok) {
    Write-Host "ffmpeg: winget install Gyan.FFmpeg (o descomprime ffmpeg y añade su bin al PATH)."
    exit 1
}
