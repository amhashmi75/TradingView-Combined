@echo off
color 0A
title TradingView Combined Workflow

echo.
echo ==================================================
echo    TradingView Combined Workflow
echo    Screenshots + Data Download + n8n Upload
echo ==================================================
echo.

REM Get the directory where this batch file is located
cd /d "%~dp0"

REM Check if Node.js dependencies are installed
if not exist "node_modules" (
    echo [!] Node.js dependencies not found.
    echo [!] Please run setup_combined.bat first.
    echo.
    pause
    exit /b 1
)

REM Check if Python dependencies are installed
python -c "import requests" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [!] Python dependencies not found.
    echo [!] Please run setup_combined.bat first.
    echo.
    pause
    exit /b 1
)

echo [*] Starting combined workflow...
echo.

REM Step 1: Run TradingView automation
echo ==================================================
echo    STEP 1: TradingView Automation
echo    (Screenshots + Data Download)
echo ==================================================
echo.

if "%1"=="" (
    echo [RUN] Starting automation for default chart URL
    node tv-download-with-screenshots-v2.js
) else (
    echo [RUN] Starting automation for: %1
    node tv-download-with-screenshots-v2.js %1
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [-] TradingView automation failed!
    echo [-] Aborting workflow.
    echo.
    pause
    exit /b 1
)

echo.
echo [+] TradingView automation completed successfully!
echo.

REM Step 2: Run n8n uploader
echo ==================================================
echo    STEP 2: n8n Upload
echo    (Uploading files to n8n webhook)
echo ==================================================
echo.

python n8n_uploader_v2.py n8n_config_v2.json

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [-] n8n upload failed!
    echo [-] Files were generated but not uploaded.
    echo.
    pause
    exit /b 1
)

echo.
echo [+] n8n upload completed successfully!
echo.

echo ==================================================
echo    Combined Workflow Complete!
echo ==================================================
echo.
pause
