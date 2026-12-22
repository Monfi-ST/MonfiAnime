# Prepara una carpeta para instalar MonfiAnime en otro PC tuyo (portátil) con TODO igual:
# el programa, tu MPV con su configuración (atajos, scripts, shaders) y tus opciones e historial.
# Las claves (.env) solo se copian si dices que sí: es para TUS equipos, no para amigos.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'MonfiAnime para otro PC'
$X = @('/NFL', '/NDL', '/NJH', '/NJS', '/NP')
Write-Host 'MONFI ANIME - preparar para otro PC' -ForegroundColor Magenta
if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
New-Item -ItemType Directory -Force $Out | Out-Null

Write-Host 'Copiando el programa...'
robocopy $Root $Out /E @X /XD .venv data logs tools .git __pycache__ .pytest_cache .ruff_cache /XF .env | Out-Null

$portable = Join-Path $Out 'portable'
New-Item -ItemType Directory -Force (Join-Path $portable 'data') | Out-Null
foreach ($f in 'settings.json', 'history.json', 'watchlist.json') {
    $p = Join-Path $Root "data\$f"
    if (Test-Path $p) { Copy-Item $p (Join-Path $portable 'data') }
}

$mpv = ''
$envFile = Join-Path $Root '.env'
if (Test-Path $envFile) {
    $m = Select-String -Path $envFile -Pattern '^MPV_PATH=(.+)$' | Select-Object -First 1
    if ($m) { $mpv = $m.Matches[0].Groups[1].Value.Trim() }
}
if ($mpv -and (Test-Path $mpv)) {
    $dir = Split-Path -Parent $mpv
    Write-Host "Copiando tu MPV ($dir)..."
    robocopy $dir (Join-Path $portable 'mpv') /E @X /XD cache watch_later /XF watch_history.jsonl *.bak* | Out-Null
} else { Write-Host 'No encuentro tu MPV: el otro PC instalará el normal.' -ForegroundColor Yellow }

$a = Read-Host 'Copiar tambien tus claves (.env: Real-Debrid, TorBox, DeepL...)? Solo si es OTRO PC TUYO. (s/N)'
if ($a -match '^[sS]') {
    $keep = Get-Content $envFile | Where-Object { $_ -notmatch '^(MPV_PATH|FFMPEG_PATH|FFPROBE_PATH)=' }
    Set-Content -Path (Join-Path $portable '.env') -Value $keep -Encoding ascii
    Write-Host 'Claves copiadas. No compartas esta carpeta con nadie.' -ForegroundColor Yellow
}
Write-Host "`nLISTO: $Out" -ForegroundColor Green
Write-Host 'Copiala al otro PC (pendrive, OneDrive...) y alli ejecuta "Instalar MonfiAnime.bat".'
