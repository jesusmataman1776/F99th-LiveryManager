@echo off
setlocal
cd /d "%~dp0"
py -3 -m venv .venv || exit /b 1
call .venv\Scripts\activate.bat || exit /b 1
python -m compileall -q app.py installer.py updater.py tests || exit /b 1
python -m unittest discover -s tests -v || exit /b 1
python -m pip install -r requirements.txt || exit /b 1
python -m PyInstaller --noconfirm --clean --onefile --windowed --name F99th-LiveryManager app.py || exit /b 1
echo Development executable: dist\F99th-LiveryManager.exe
