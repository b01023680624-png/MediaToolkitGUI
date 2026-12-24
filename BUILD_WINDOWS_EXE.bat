@echo off
setlocal
cd /d "%~dp0"

title Building MediaToolkitGUI.exe...

where py >nul 2>nul
if %errorlevel%==0 (
    set "PY_CMD=py -3"
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        set "PY_CMD=python"
    ) else (
        echo Python 3.10+ is required to build the .exe.
        start https://www.python.org/downloads/
        pause
        exit /b 1
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating virtual environment...
    %PY_CMD% -m venv .venv
)

echo [2/4] Installing PySide6 and PyInstaller...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\pip.exe" install -r requirements-dev.txt
if errorlevel 1 (
    echo Failed to install build dependencies.
    pause
    exit /b 1
)

echo [3/4] Downloading N_m3u8DL-RE, FFmpeg, and mp4decrypt into tools\...
".venv\Scripts\python.exe" setup_tools.py

echo [4/4] Building standalone MediaToolkitGUI.exe...
".venv\Scripts\python.exe" build_exe.py
if errorlevel 1 (
    echo Build failed!
    pause
    exit /b 1
)

copy /Y "dist\MediaToolkitGUI.exe" "MediaToolkitGUI.exe" >nul

:: Create a Desktop shortcut automatically
powershell -NoProfile -Command "$s=(New-Object -COM WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\MediaToolkit GUI.lnk'); $s.TargetPath='%~dp0MediaToolkitGUI.exe'; $s.WorkingDirectory='%~dp0'; $s.Save()"

echo.
echo ============================================================
echo DONE! MediaToolkitGUI.exe is ready and a shortcut was added
echo to your Desktop. You can now double-click it anytime!
echo ============================================================
pause
