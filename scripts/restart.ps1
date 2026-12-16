# Reinicia MonfiAnime (p.ej. tras cambios de código).
# El acceso directo "Reiniciar MonfiAnime" lo llama con -Popup para mostrar el resultado.
param([switch]$Popup)
. (Join-Path $PSScriptRoot '_common.ps1')

Stop-MonfiAnime
Start-Sleep -Seconds 1
Start-MonfiAnime
$ok = Wait-MonfiHealth

$msg = if ($ok) { 'MonfiAnime reiniciado y funcionando.' } else { "MonfiAnime no responde. Revisa $LogFile" }
Write-Host $msg
if ($Popup) {
    $timeout = if ($ok) { 3 } else { 0 }
    $icon = if ($ok) { 64 } else { 48 }
    $null = (New-Object -ComObject WScript.Shell).Popup($msg, $timeout, 'MonfiAnime', $icon)
}
if (-not $ok) { exit 1 }
