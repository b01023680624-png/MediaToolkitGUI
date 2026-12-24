@echo off
setlocal
cd /d "%~dp0"

title MediaToolkit GUI Launcher

:: Check if a compiled EXE already exists
if exist "MediaToolkitGUI.exe" (
    start "" "%~dp0MediaToolkitGUI.exe"
    exit /b 0
)
if exist "dist\MediaToolkitGUI.exe" (
    start "" "%~dp0dist\MediaToolkitGUI.exe"
    exit /b 0
)

:: Find Python
where py >nul 2>nul
if %errorlevel%==0 (
    set "PY_CMD=py -3"
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        set "PY_CMD=python"
    ) else (
        echo Python 3.10+ is not installed.
        echo Opening Python download page...
        start https://www.python.org/downloads/
        echo Please install Python (check "Add python.exe to PATH"), then double-click START_WINDOWS.bat again.
        pause
        exit /b 1
    )
)

:: First-time automatic environment setup
if not exist ".venv\Scripts\pythonw.exe" (
    echo [1/3] Setting up MediaToolkit GUI for the first time...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo Failed to create Python virtual environment.
        pause
        exit /b 1
    )
    echo [2/3] Installing GUI framework (PySide6)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv\Scripts\pip.exe" install -r requirements.txt
    if errorlevel 1 (
        echo Failed to install dependencies.
        pause
        exit /b 1
    )
    echo [3/3] Downloading N_m3u8DL-RE, FFmpeg, and mp4decrypt into tools\...
    ".venv\Scripts\python.exe" setup_tools.py
)

:: Launch cleanly without keeping a console window open
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py"
exit /b 0
