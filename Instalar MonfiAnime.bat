@echo off
title Instalar MonfiAnime
if not exist "%~dp0scripts\install.ps1" (
  echo Falta el archivo scripts\install.ps1.
  echo.
  echo Puede ser por dos cosas:
  echo  1. No has descomprimido el ZIP entero: clic derecho en el ZIP, "Extraer todo",
  echo     y abre este archivo desde la carpeta nueva.
  echo  2. Tu antivirus lo ha quitado: mira su historial de proteccion.
  echo.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1"
echo.
pause
