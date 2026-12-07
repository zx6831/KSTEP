@echo off
setlocal
cd /d "%~dp0"
set "WORKBENCH_PYTHON=%USERPROFILE%\anaconda3\envs\DeepLearning\python.exe"
if not exist "%WORKBENCH_PYTHON%" (
    echo [ERROR] DeepLearning Python not found.
    pause
    exit /b 1
)
"%WORKBENCH_PYTHON%" -X utf8 scripts\run_local_workbench.py %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo [ERROR] Local workbench exited with code %EXIT_CODE%.
    if "%~1"=="" pause
)
exit /b %EXIT_CODE%
