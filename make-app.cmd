@echo off
rem Windows: install Disk Eraser for this user and put its icon on the Desktop.
rem (On a Mac run ./make-app.sh instead.)
setlocal
cd /d "%~dp0"
set "PYTHON="
call :try py -3
if not defined PYTHON call :try python
if not defined PYTHON for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do call :try "%%D\python.exe"
if not defined PYTHON for /d %%D in ("%ProgramFiles%\Python3*") do call :try "%%D\python.exe"
if not defined PYTHON (
    echo Python 3.9 or newer was not found. Install it, then run this again:
    echo     winget install -e --id Python.Python.3.13
    exit /b 1
)
%PYTHON% -B -E -s eraser\winsetup.py
exit /b %ERRORLEVEL%

:try
%* -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if not errorlevel 1 set "PYTHON=%*"
exit /b 0
