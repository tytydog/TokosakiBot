@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
 python -m venv .venv || exit /b 1
 .venv\Scripts\python.exe -m pip install -r requirements-local.txt || exit /b 1
)
if exist private\qq-bot.json (
 .venv\Scripts\python.exe -c "import websockets; assert 15 <= int(websockets.__version__.split('.')[0]) < 17" 2>nul || .venv\Scripts\python.exe -m pip install "websockets>=15,<17" || exit /b 1
)
if not exist private\bge\model_quantized.onnx .venv\Scripts\python.exe download_model.py
.venv\Scripts\python.exe local.py
if errorlevel 1 pause
