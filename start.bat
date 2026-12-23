@echo off
setlocal

rem Resolve paths relative to this file, regardless of the caller's working directory.
set "ROOT=%~dp0"
set "PYTHONW=%ROOT%cpy\pythonw.exe"
set "GUI=%ROOT%src\gui.py"
set "SHORTCUT_HELPER=%ROOT%src\create_shortcut.vbs"

rem Check the portable runtime and GUI before attempting to start.
if not exist "%PYTHONW%" (
    echo LtMAO could not start: bundled Python was not found.
    echo Expected: "%PYTHONW%"
    pause
    exit /b 1
)
if not exist "%GUI%" (
    echo LtMAO could not start: GUI entry point was not found.
    echo Expected: "%GUI%"
    pause
    exit /b 1
)

rem Create or refresh the desktop shortcut. A shortcut failure must not block
rem the main GUI from launching.
if exist "%SHORTCUT_HELPER%" (
    if exist "%SystemRoot%\System32\cscript.exe" (
        "%SystemRoot%\System32\cscript.exe" //nologo "%SHORTCUT_HELPER%" "%ROOT%"
        if errorlevel 1 echo Warning: Could not create the LtMAO desktop shortcut.
    )
)

rem Launch from the repository root so every relative resource path is stable.
start "" /D "%ROOT%" "%PYTHONW%" "%GUI%"
exit /b 0
