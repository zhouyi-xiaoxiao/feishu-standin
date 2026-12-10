@echo off
setlocal
set "PYTHONUTF8=1"
where python >nul 2>nul
if errorlevel 1 goto :use_py
python "%~dp0standin" %*
exit /b %ERRORLEVEL%
:use_py
py -3 "%~dp0standin" %*
exit /b %ERRORLEVEL%
