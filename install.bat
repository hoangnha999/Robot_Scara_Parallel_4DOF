@echo off
setlocal
set "ROOT=%~dp0"
set "VENV_PYTHON=%ROOT%.venv\Scripts\python.exe"

if exist "%ROOT%.venv\" goto check_venv

py -3.12 -c "import sys; assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32" >nul 2>&1
if not errorlevel 1 (
    py -3.12 -m venv "%ROOT%.venv"
) else (
    python -c "import sys; assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32" >nul 2>&1
    if errorlevel 1 (
        echo ERROR: Install Python 3.12 64-bit and the Python launcher, or add Python to PATH.
        exit /b 1
    )
    python -m venv "%ROOT%.venv"
)
if errorlevel 1 (
    echo ERROR: Could not create the virtual environment.
    exit /b 1
)

:check_venv
if not exist "%VENV_PYTHON%" (
    echo ERROR: .venv already exists but its Python executable is missing.
    echo Fix or rename .venv, then run this script again.
    exit /b 1
)
"%VENV_PYTHON%" -c "import sys, tkinter; assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32"
if errorlevel 1 (
    echo ERROR: .venv must use Python 3.12 64-bit with Tkinter available.
    echo Fix or rename .venv, then run this script again.
    exit /b 1
)

"%VENV_PYTHON%" -m pip install -r "%ROOT%requirements.txt"
if errorlevel 1 (
    echo ERROR: Dependency installation failed. Check the output above and try again.
    exit /b 1
)

echo.
echo Installation complete.
echo From the project folder, run: .venv\Scripts\python.exe run.py
echo Astra depth also requires the Orbbec driver and OpenNI2 runtime.
exit /b 0
