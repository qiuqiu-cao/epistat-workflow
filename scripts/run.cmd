@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "PROJECT_ROOT=%%~fI"
set "PROJECT_PYTHON=%PROJECT_ROOT%\.venv\Scripts\python.exe"
if not exist "%PROJECT_PYTHON%" (
    echo Project Python missing. Run: python "%PROJECT_ROOT%\scripts\bootstrap.py" --restore 1>&2
    exit /b 1
)
pushd "%PROJECT_ROOT%" >nul
if "%~1"=="" goto :default_status
"%PROJECT_PYTHON%" -X utf8 -m epistat %*
set "TASK_EXIT=%ERRORLEVEL%"
goto :cleanup
:default_status
"%PROJECT_PYTHON%" -X utf8 -m epistat status
set "TASK_EXIT=%ERRORLEVEL%"
:cleanup
popd >nul
exit /b %TASK_EXIT%
