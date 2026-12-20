@echo off
setlocal
python "%~dp0server.py" %*
set "hub_exit=%errorlevel%"
if not "%hub_exit%"=="0" pause
exit /b %hub_exit%
