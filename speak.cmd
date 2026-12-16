@echo off
setlocal
set "HERE=%~dp0"
set "PYTHONUTF8=1"
if exist "%HERE%VoxSpeak.exe" (
  "%HERE%VoxSpeak.exe" %*
  exit /b %ERRORLEVEL%
)
"%HERE%.venv\Scripts\python.exe" "%HERE%speak.py" %*
