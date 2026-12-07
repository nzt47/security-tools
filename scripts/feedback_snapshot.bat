@echo off
rem Yunshu feedback snapshot (read-only). Works WITHOUT the backend running.
rem Generates data\exports\offline\feedback_latest.html and opens it in the default browser.
setlocal
set "ROOT=%~dp0.."
python "%ROOT%\scripts\offline_snapshot.py" --open
if errorlevel 1 pause
endlocal
