@echo off
title Preparar MonfiAnime para otro PC
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\export.ps1"
echo.
pause
