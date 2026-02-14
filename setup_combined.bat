@echo off
color 0B
title TradingView Combined - Setup

echo.
echo ==================================================
echo    TradingView Combined Workflow - Setup
echo ==================================================
echo.

REM Get the directory where this batch file is located
cd /d "%~dp0"

echo [*] Current directory: %CD%
echo.

REM Create necessary directories
echo [*] Creating output directories...
if not exist "downloads" mkdir downloads
if not exist "downloads\screenshots" mkdir downloads\screenshots
if not exist "downloads\screenshots\Archive" mkdir downloads\screenshots\Archive
if not exist "downloads\Archive" mkdir downloads\Archive
echo [+] Directories created.
echo.

REM Check for Node.js
echo [*] Checking for Node.js...
where node >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [-] Node.js is not installed or not in PATH.
    echo [-] Please install Node.js from https://nodejs.org/
    echo.
    pause
    exit /b 1
)
node --version
echo [+] Node.js found.
echo.

REM Install Node.js dependencies
echo [*] Installing Node.js dependencies (this may take a few minutes)...
call npm install
if %ERRORLEVEL% NEQ 0 (
    echo [-] Failed to install Node.js dependencies.
    echo.
    pause
    exit /b 1
)
echo [+] Node.js dependencies installed.
echo.

REM Install Playwright browsers
echo [*] Installing Playwright browsers (this may take several minutes)...
call npx playwright install chromium
if %ERRORLEVEL% NEQ 0 (
    echo [-] Failed to install Playwright browsers.
    echo.
    pause
    exit /b 1
)
echo [+] Playwright browsers installed.
echo.

REM Check for Python
echo [*] Checking for Python...
where python >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [-] Python is not installed or not in PATH.
    echo [-] Please install Python 3 from https://www.python.org/
    echo.
    pause
    exit /b 1
)
python --version
echo [+] Python found.
echo.

REM Install Python dependencies
echo [*] Installing Python dependencies...
python -m pip install -r requirements_n8n.txt
if %ERRORLEVEL% NEQ 0 (
    echo [-] Failed to install Python dependencies.
    echo.
    pause
    exit /b 1
)
echo [+] Python dependencies installed.
echo.

echo ==================================================
echo    Setup Complete!
echo ==================================================
echo.
echo You can now run the combined workflow using:
echo   run_combined_workflow.bat
echo.
pause
