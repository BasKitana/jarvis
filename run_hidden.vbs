' Runs a command line completely hidden — no console window, no flash, no focus steal.
' Usage:  wscript run_hidden.vbs "<command to run>"
Set sh = CreateObject("WScript.Shell")
If WScript.Arguments.Count > 0 Then
    sh.Run WScript.Arguments(0), 0, False
End If
