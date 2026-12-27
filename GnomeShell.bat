@echo off
set "GS_LAUNCHER=2"
title GnomeShell
setlocal
set "HERE=%~dp0"
set "BL="
if exist "%HERE%blender_path.txt" set /p BL=<"%HERE%blender_path.txt"
if defined BL set "BL=%BL:"=%"
if not exist "%BL%" for /d %%D in ("%ProgramFiles%\Blender Foundation\Blender 5*") do set "BL=%%D\blender.exe"
if not exist "%BL%" for /f "delims=" %%P in ('where blender 2^>nul') do set "BL=%%P"
if not exist "%BL%" if exist "%ProgramFiles(x86)%\Steam\steamapps\common\Blender\blender.exe" set "BL=%ProgramFiles(x86)%\Steam\steamapps\common\Blender\blender.exe"
if not exist "%BL%" (
  if not exist "%HERE%blender_path.txt" echo C:\Program Files\Blender Foundation\Blender 5.2\blender.exe> "%HERE%blender_path.txt"
  powershell -NoProfile -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show('GnomeShell could not find Blender 5.2. Open blender_path.txt in the GnomeShell folder, put the full path to blender.exe on the first line, save it, and start GnomeShell again.','GnomeShell') | Out-Null"
  if /i not "%~1"=="hidden" pause
  exit /b 1
)
echo.
echo   Starting GnomeShell with "%BL%"
echo   The GnomeShell window will open in a moment. Closing it quits GnomeShell.
echo.
rem A GnomeShell still running from before (finishing a job, or stuck) keeps GnomeShell.log
rem open, and sending output to a file that is open makes Windows skip starting Blender at all.
rem So use the first log that is free.
set "LOG="
for %%L in ("%TEMP%\GnomeShell.log" "%TEMP%\GnomeShell-2.log" "%TEMP%\GnomeShell-3.log") do if not defined LOG (2>nul (>>%%L echo off) && set "LOG=%%~L")
if not defined LOG set "LOG=%TEMP%\GnomeShell-%RANDOM%.log"
:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
rem The colons above are padding: an older launcher that was running when this file was installed
rem reads on from inside them once its GnomeShell quits, skips them as a label, and stops here.
if not "%GS_LAUNCHER%"=="2" exit /b
rem The launch and the exit are one block, so cmd has read this whole file before Blender starts.
rem An update can replace this file while GnomeShell runs; cmd then has nothing more to read from
rem it, so it can't run part of the new file (and start a second GnomeShell) when this one quits.
(
  "%BL%" -b --factory-startup --python "%HERE%engine\server.py" > "%LOG%" 2>&1
  exit /b
)
