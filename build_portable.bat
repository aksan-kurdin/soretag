@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=%CD%\.venv\Scripts\python.exe"
set "STAGE=%CD%\build\portable"
set "STAGED_APP=%STAGE%\dist\SORETAG"
set "APP_DIR=%CD%\dist\SORETAG"

if not exist "%PYTHON%" (
    echo Project virtual environment not found: .venv
    echo Create it with Python 3.11 or newer: py -3 -m venv .venv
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

if not exist "%STAGED_APP%\SORETAG.exe" (
    echo PyInstaller did not create the expected executable.
    exit /b 1
)
if not exist "%STAGED_APP%\runtime" (
    echo PyInstaller did not create the expected runtime directory.
    exit /b 1
)
if not exist "%APP_DIR%" mkdir "%APP_DIR%"
if errorlevel 1 exit /b 1
if exist "%APP_DIR%\runtime.old" (
    echo Found runtime.old from an earlier interrupted build.
    echo Inspect it before removing it, then run this script again.
    exit /b 1
)
if exist "%APP_DIR%\runtime.new" rmdir /s /q "%APP_DIR%\runtime.new"
if errorlevel 1 exit /b 1

xcopy "%STAGED_APP%\runtime" "%APP_DIR%\runtime.new\" /E /I /Y >nul
if errorlevel 2 (
    if exist "%APP_DIR%\runtime.new" rmdir /s /q "%APP_DIR%\runtime.new"
    echo Could not stage the new runtime directory.
    exit /b 1
)

if exist "%APP_DIR%\runtime" (
    move "%APP_DIR%\runtime" "%APP_DIR%\runtime.old" >nul
    if errorlevel 1 (
        rmdir /s /q "%APP_DIR%\runtime.new"
        echo Could not replace the runtime. Close SORETAG and retry.
        exit /b 1
    )
)

move "%APP_DIR%\runtime.new" "%APP_DIR%\runtime" >nul
if errorlevel 1 (
    if exist "%APP_DIR%\runtime.old" move "%APP_DIR%\runtime.old" "%APP_DIR%\runtime" >nul
    echo Could not activate the new runtime.
    exit /b 1
)

copy /Y "%STAGED_APP%\SORETAG.exe" "%APP_DIR%\SORETAG.exe" >nul
if errorlevel 1 (
    rmdir /s /q "%APP_DIR%\runtime"
    if exist "%APP_DIR%\runtime.old" move "%APP_DIR%\runtime.old" "%APP_DIR%\runtime" >nul
    echo Could not replace SORETAG.exe. Close the app and retry.
    exit /b 1
)

if exist "%APP_DIR%\runtime.old" rmdir /s /q "%APP_DIR%\runtime.old"
if not exist "%APP_DIR%\data" mkdir "%APP_DIR%\data"
if errorlevel 1 exit /b 1

echo Portable package updated at: %APP_DIR%
exit /b 0
