@echo off
start "" "%~dp0cpy\pythonw.exe" "%~dp0src\gui.py"

if not exist "%~dp0LtMAO.lnk" (
    "%~dp0cpy\pythonw.exe" "%~dp0src\create_launch_shortcut.py"
)
