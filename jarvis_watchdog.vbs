' Silent watchdog for Jarvis. Keeps the Telegram bridge AND the voice core alive,
' relaunching either one fully HIDDEN (no window, no flash). Run by a scheduled task
' via wscript so nothing — not even PowerShell — ever shows a window.
Option Explicit
Dim wmi, sh, fso, debugMode
Set wmi = GetObject("winmgmts:\\.\root\cimv2")
Set sh  = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
debugMode = fso.FileExists("C:\\Users\\kitan\\jarvis-public\jarvis_debug.flag")

Sub EnsureRunning(matchText, batPath, silentFlag)
    Dim col, p, found, style
    found = False
    Set col = wmi.ExecQuery("SELECT CommandLine FROM Win32_Process WHERE Name='python.exe'")
    For Each p In col
        If Not IsNull(p.CommandLine) Then
            If InStr(LCase(p.CommandLine), LCase(matchText)) > 0 Then found = True
        End If
    Next
    If Not found Then
        If silentFlag <> "" Then
            Dim f : Set f = fso.CreateTextFile(silentFlag, True) : f.Close   ' restart silently (no greeting)
        End If
        If debugMode Then style = 1 Else style = 0   ' 0 = hidden, 1 = visible (debug)
        sh.Run """" & batPath & """", style, False
    End If
End Sub

' Telegram bridge — always connected.
EnsureRunning "jarvis_telegram", "C:\\Users\\kitan\\jarvis-public\start_jarvis_telegram.bat", ""
' Voice core — always available, restart silently.
EnsureRunning "jarvis.py", "C:\\Users\\kitan\\jarvis-public\start_jarvis.bat", "C:\\Users\\kitan\\jarvis-public\jarvis_silent_boot.flag"
