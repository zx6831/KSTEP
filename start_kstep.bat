@echo off
setlocal
cd /d "%~dp0"

if not exist "%USERPROFILE%\anaconda3\envs\DeepLearning\python.exe" (
    echo [ERROR] DeepLearning Python not found.
    pause
    exit /b 1
)

set "GUI_ENTRY=scripts\run_configured_gui.py"
if "%~1"=="--local" set "GUI_ENTRY=scripts\run_bitget_vnpy_gui.py"
if "%~1"=="--check" set "GUI_ENTRY=scripts\run_bitget_vnpy_gui.py"
if "%~1"=="--qt-smoke" set "GUI_ENTRY=scripts\run_bitget_vnpy_gui.py"
if "%~1"=="--close-smoke" set "GUI_ENTRY=scripts\run_bitget_vnpy_gui.py"
"%USERPROFILE%\anaconda3\envs\DeepLearning\python.exe" "%GUI_ENTRY%" %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] KSTEP workbench exited with code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
