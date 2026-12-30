@echo off
rem Runs the skill's scripts with a working Python / Node, installing them on first use. See hpdenv.py.
rem   hpd setup | hpd doctor | hpd build.py ... | hpd check.mjs ... | hpd python ... | hpd node ...
setlocal
if not defined HPD_HOME set "HPD_HOME=%USERPROFILE%\.house-plan-designer"
set "PYTHONUTF8=1"
set "PYTHONHOME="
set "PYTHONPATH="
set "PY=%HPD_HOME%\python\python.exe"
if exist "%PY%" goto run
set "PY=%HPD_HOME%\venv\Scripts\python.exe"
if exist "%PY%" "%PY%" -c "pass" >nul 2>nul && goto run
rem "python" may be the Microsoft Store placeholder: only trust it if it really runs
set "PY=python"
python -c "import sys;sys.exit(sys.version_info<(3,8))" >nul 2>nul && goto run
py -3 -c "import sys;sys.exit(sys.version_info<(3,8))" >nul 2>nul && goto runpy
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
if errorlevel 1 exit /b 3
set "PY=%HPD_HOME%\python\python.exe"
:run
"%PY%" "%~dp0hpdenv.py" %*
exit /b %errorlevel%
:runpy
py -3 "%~dp0hpdenv.py" %*
exit /b %errorlevel%
