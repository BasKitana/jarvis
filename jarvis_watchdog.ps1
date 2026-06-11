# Keeps Jarvis's services alive and SILENT. If a service is down, relaunch it fully hidden
# (no window, no flash). Runs from a scheduled task at logon + every couple of minutes.
# Production = hidden. Debug = visible (drop a jarvis_debug.flag file).
$debug = Test-Path "C:\Users\kitan\jarvis_debug.flag"

function Ensure-Running {
    param([string]$Match, [string]$Bat, [string]$SilentFlag)
    $running = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
               Where-Object { $_.CommandLine -match $Match }
    if (-not $running) {
        if ($SilentFlag) { New-Item -ItemType File -Path $SilentFlag -Force | Out-Null }  # restart silently (no greeting)
        if ($debug) {
            Start-Process -FilePath $Bat
        } else {
            Start-Process -FilePath "wscript.exe" `
                -ArgumentList "`"C:\Users\kitan\run_hidden.vbs`"", "`"$Bat`"" -WindowStyle Hidden
        }
    }
}

# Telegram bridge — always connected.
Ensure-Running -Match 'jarvis_telegram' -Bat "C:\Users\kitan\start_jarvis_telegram.bat"

# Voice core — always available. Silent flag so a crash-recovery restart doesn't announce itself.
Ensure-Running -Match 'jarvis\.py' -Bat "C:\Users\kitan\start_jarvis.bat" `
    -SilentFlag "C:\Users\kitan\jarvis_silent_boot.flag"
