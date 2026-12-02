@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=%CD%\.venv\Scripts\python.exe"
set "STAGE=%CD%\build\exe_update"
set "BASE_PACKAGE=%CD%\dist\SORETAG"
set "UPDATE_DIR=%CD%\dist\updates"

if not exist "%PYTHON%" (
    echo Project virtual environment not found: .venv
    echo Create it with Python 3.11 or newer: py -3 -m venv .venv
    exit /b 1
)
if not exist "%BASE_PACKAGE%\runtime" (
    echo Build the portable package first with build_portable.bat.
    exit /b 1
)

"%PYTHON%" -m pip install -e ".[build]"
if errorlevel 1 exit /b 1

"%PYTHON%" -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --windowed ^
    --onedir ^
    --name SORETAG ^
    --contents-directory runtime ^
    --paths src ^
    --collect-all imageio_ffmpeg ^
    --distpath "%STAGE%\dist" ^
    --workpath "%STAGE%\work" ^
    --specpath "%STAGE%\spec" ^
    src\audio_manager\__main__.py
if errorlevel 1 exit /b 1

if not exist "%STAGE%\dist\SORETAG\SORETAG.exe" (
    echo PyInstaller did not create the expected executable.
    exit /b 1
)
if not exist "%UPDATE_DIR%" mkdir "%UPDATE_DIR%"
if errorlevel 1 exit /b 1
copy /Y "%STAGE%\dist\SORETAG\SORETAG.exe" "%UPDATE_DIR%\SORETAG.exe" >nul
if errorlevel 1 exit /b 1

echo EXE-only update created at: %UPDATE_DIR%\SORETAG.exe
echo Replace the app EXE while SORETAG is closed. Keep the existing runtime folder.
exit /b 0
