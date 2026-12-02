@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3.12 -m venv .venv || exit /b 1
call .venv\Scripts\activate.bat || exit /b 1
python -m pip install -r requirements-auth.txt -r requirements-qt.txt -r requirements-publisher.txt || exit /b 1
python -m compileall -q qt_app.py discord_gate.py app.py installer.py updater.py tests || exit /b 1
python -m unittest discover -s tests -v || exit /b 1
python -m PyInstaller --noconfirm --clean --onefile --windowed --name F99th-LiveryManager-v0.4.0-dev qt_app.py || exit /b 1
echo Development executable: dist\F99th-LiveryManager-v0.4.0-dev.exe
