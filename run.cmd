@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto local_env
if exist "..\lab4\.venv\Scripts\python.exe" goto lab_env
where py >nul 2>nul
if errorlevel 1 goto python_command
py -3 -m venv .venv
if errorlevel 1 goto failed
goto install

:python_command
python -m venv .venv
if errorlevel 1 goto failed

:install
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed

:local_env
".venv\Scripts\python.exe" -c "import simpy" >nul 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -X utf8 -m warehouse %*
if errorlevel 1 goto failed
exit /b 0

:lab_env
"..\lab4\.venv\Scripts\python.exe" -X utf8 -m warehouse %*
if errorlevel 1 goto failed
exit /b 0

:failed
echo Warehouse failed to start. See README.md for setup and launch instructions.
pause
exit /b 1
