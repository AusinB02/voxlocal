@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo VoxLocal is not set up. Run: uv venv .venv --python 3.12
  echo Then: uv pip install --python .venv\Scripts\python.exe -r requirements.txt
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" main.py
