@echo off
REM Start a fresh Jarvis, then kill ONLY the old python + old host cmd (by PID).
REM Never scan for "jarvis" in command lines — that was killing the NEW instance too.
REM Args: %1 = old python PID, %2 = old host cmd PID (0 = skip)
setlocal
set PY_PID=%~1
set CMD_PID=%~2

if exist "%USERPROFILE%\jarvis_debug.flag" (
    start "" "%USERPROFILE%\start_jarvis.bat"
) else (
    wscript "%USERPROFILE%\run_hidden.vbs" "%USERPROFILE%\start_jarvis.bat"
)

REM Let the new python process actually start before we kill the old one.
timeout /t 4 /nobreak >nul

if not "%PY_PID%"=="" if not "%PY_PID%"=="0" (
    taskkill /PID %PY_PID% /F >nul 2>&1
)
if not "%CMD_PID%"=="" if not "%CMD_PID%"=="0" (
    taskkill /PID %CMD_PID% /F >nul 2>&1
)

endlocal
