"""Show / hide Jarvis's background terminal — and guarantee you can always see the chat.

Jarvis's voice core + Telegram bridge run with HIDDEN console windows (output is kept, just
off-screen). This script:
  1. Finds those real consoles ROBUSTLY (by class = console + title containing "jarvis",
     instead of a brittle exact-title match) and shows / hides / toggles them.
  2. If no real console can be found or shown, it opens a live CHAT VIEWER window that tails
     today's conversation — so Ctrl+Alt+J ALWAYS shows you the chat.

Launched fresh on every Ctrl+Alt+J press (and by the desktop shortcuts), so edits here take
effect immediately with no Jarvis restart.

Usage:  pythonw jarvis_console.py show | hide | toggle
"""
import os
import sys
import subprocess
import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

SW_HIDE, SW_SHOWNORMAL, SW_SHOW, SW_RESTORE = 0, 1, 5, 9
CREATE_NEW_CONSOLE = 0x00000010

PYTHON_EXE = r"C:/Users/kitan/jarvis-public/jarvis-public\AppData\Local\Programs\Python\Python313\python.exe"
CHAT_VIEWER = r"C:/Users/kitan/jarvis-public/jarvis-public\jarvis_chat_viewer.py"

# Real Jarvis consoles use the classic console class; the chat viewer titles itself "Jarvis Chat".
# Windows Terminal / pseudo-console classes are included so this keeps working if the host changes.
CONSOLE_CLASSES = ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow")

EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _is_jarvis_console(hwnd):
    try:
        if "jarvis" not in _title(hwnd).lower():
            return False
        # Class filter so we never grab the Cursor editor / chat window that mentions "jarvis".
        return _class(hwnd) in CONSOLE_CLASSES
    except Exception:
        return False


def _find():
    wins = []

    def collect(hwnd, _lparam):
        if _is_jarvis_console(hwnd):
            wins.append(hwnd)
        return True

    user32.EnumWindows(EnumProc(collect), 0)
    return wins


def _force_foreground(hwnd):
    """Reveal a hidden/minimized console and pull it to the front as reliably as Windows allows."""
    try:
        user32.ShowWindow(hwnd, SW_SHOW)       # un-hide
        user32.ShowWindow(hwnd, SW_RESTORE)    # un-minimize / restore size
        user32.BringWindowToTop(hwnd)
        # foreground-lock workaround: briefly attach to the current foreground thread
        try:
            fg = user32.GetForegroundWindow()
            this_tid = kernel32.GetCurrentThreadId()
            fg_tid = user32.GetWindowThreadProcessId(fg, None)
            tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
            user32.AttachThreadInput(this_tid, fg_tid, True)
            user32.AttachThreadInput(this_tid, tgt_tid, True)
            user32.SetForegroundWindow(hwnd)
            user32.AttachThreadInput(this_tid, fg_tid, False)
            user32.AttachThreadInput(this_tid, tgt_tid, False)
        except Exception:
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _open_chat_viewer():
    """Open the live chat viewer in its own visible console. Returns True on success."""
    try:
        if os.path.exists(CHAT_VIEWER):
            subprocess.Popen([PYTHON_EXE, CHAT_VIEWER], creationflags=CREATE_NEW_CONSOLE)
            return True
    except Exception:
        pass
    return False


def apply(action):
    wins = _find()

    if action == "toggle":
        any_visible = any(user32.IsWindowVisible(h) for h in wins)
        action = "hide" if (wins and any_visible) else "show"

    if action == "hide":
        for h in wins:
            user32.ShowWindow(h, SW_HIDE)
        return [_title(h) for h in wins]

    # show
    if wins:
        shown_any = False
        for h in wins:
            _force_foreground(h)
            if user32.IsWindowVisible(h):
                shown_any = True
        # If the real hidden console refused to reveal, guarantee the chat anyway.
        if not shown_any:
            _open_chat_viewer()
        return [_title(h) for h in wins]

    # Nothing to reveal (hidden console unshowable, running under pythonw, etc.) — guarantee
    # the chat is visible by opening the live viewer.
    _open_chat_viewer()
    return []


if __name__ == "__main__":
    apply(sys.argv[1].lower() if len(sys.argv) > 1 else "show")
