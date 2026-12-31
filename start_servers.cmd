@echo off
rem Starts Ollama and ComfyUI for this project, reachable from this PC only.
rem Close the two windows that open to stop them. Settings: decision M11 in docs\DECISIONS.md.
setlocal
set "HOME_DIR=%LOCALAPPDATA%\LocalAIWorkshop"
set "COMFY=%HOME_DIR%\comfyui\ComfyUI_windows_portable"
set "OLLAMA=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if not exist "%OLLAMA%" echo Ollama not found: %OLLAMA% & exit /b 1
if not exist "%COMFY%\python_embeded\python.exe" echo ComfyUI not found: %COMFY% & exit /b 1

set OLLAMA_HOST=127.0.0.1:11434
set OLLAMA_NO_CLOUD=1
set OLLAMA_NUM_PARALLEL=1
set OLLAMA_MAX_LOADED_MODELS=1
set OLLAMA_FLASH_ATTENTION=1
set OLLAMA_KV_CACHE_TYPE=q8_0

curl -s -m 2 http://127.0.0.1:11434/api/version >nul 2>&1
if errorlevel 1 (start "Ollama" "%OLLAMA%" serve) else (echo Ollama is already running. It may have other memory settings.)
curl -s -m 2 http://127.0.0.1:8188/system_stats >nul 2>&1
if errorlevel 1 (start "ComfyUI" /D "%COMFY%" python_embeded\python.exe -s ComfyUI\main.py --listen 127.0.0.1 --disable-api-nodes --disable-auto-launch --extra-model-paths-config "%HOME_DIR%\extra_model_paths.yaml") else (echo ComfyUI is already running.)
endlocal
