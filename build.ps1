$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    uv venv .venv --python 3.12
}
uv pip install --python ".venv\Scripts\python.exe" -r requirements.txt
.venv\Scripts\python.exe tools\make_icon.py
uv pip install --python ".venv\Scripts\python.exe" "pyinstaller==6.22.3"

.venv\Scripts\pyinstaller.exe `
    --noconfirm `
    --clean `
    --windowed `
    --name VoxLocal `
    --icon "assets\voxlocal.ico" `
    --version-file "version_info.txt" `
    --add-data "assets;assets" `
    --collect-all faster_whisper `
    --collect-all ctranslate2 `
    --collect-all tokenizers `
    --collect-all onnxruntime `
    --collect-all av `
    --collect-all sounddevice `
    --collect-all customtkinter `
    --collect-all kokoro_onnx `
    --collect-all espeakng_loader `
    --copy-metadata huggingface-hub `
    --copy-metadata faster-whisper `
    --copy-metadata ctranslate2 `
    --copy-metadata tokenizers `
    --copy-metadata onnxruntime `
    --copy-metadata kokoro-onnx `
    --exclude-module torch `
    --exclude-module pandas `
    --exclude-module matplotlib `
    --exclude-module scipy `
    main.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

.venv\Scripts\pyinstaller.exe `
    --noconfirm `
    --clean `
    --console `
    --onefile `
    --name VoxSpeak `
    --distpath "dist\VoxLocal" `
    --workpath "build\VoxSpeak" `
    --specpath "build" `
    speak.py

if ($LASTEXITCODE -ne 0) {
    throw "VoxSpeak build failed with exit code $LASTEXITCODE"
}

Copy-Item "speak.cmd" "dist\VoxLocal\speak.cmd" -Force
Write-Host ""
Write-Host "Built: $PSScriptRoot\dist\VoxLocal\VoxLocal.exe"
