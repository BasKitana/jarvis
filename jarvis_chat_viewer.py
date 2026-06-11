"""Jarvis — live chat viewer.

A visible terminal that mirrors today's conversation between Bassam and Jarvis in real time.
Opened by Ctrl+Alt+J (via jarvis_console.py) whenever Jarvis's real hidden terminal can't be
shown, so you can always read the chat. It tails the working-memory log and prints new lines as
they're written.

Run directly:  python jarvis_chat_viewer.py
"""
import os
import sys
import time
import ctypes

CONVO_TODAY = r"C:/Users/kitan/jarvis-public/jarvis-public\Documents\Personal\KITANA\Jarvis Notes\Memory\Bassam Convo Today.md"

# Title this window "Jarvis Chat" so jarvis_console.py can find + hide/show it like the real one.
try:
    ctypes.windll.kernel32.SetConsoleTitleW("Jarvis Chat")
except Exception:
    pass

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def _emit(text):
    try:
        print(text, end="", flush=True)
    except Exception:
        # last-resort: strip anything the console can't encode
        sys.stdout.buffer.write(text.encode("utf-8", "replace"))
        sys.stdout.flush()


def main():
    bar = "=" * 64
    _emit(bar + "\n")
    _emit("  JARVIS — live chat   (mirrors today's conversation)\n")
    _emit("  Press Ctrl+Alt+J to hide/show, or just close this window.\n")
    _emit(bar + "\n\n")

    # print whatever already happened today
    last_size = 0
    if os.path.exists(CONVO_TODAY):
        try:
            with open(CONVO_TODAY, encoding="utf-8", errors="ignore") as f:
                _emit(f.read())
            last_size = os.path.getsize(CONVO_TODAY)
        except Exception:
            pass
    else:
        _emit("(No conversation yet today — start talking to Jarvis.)\n")

    # tail for new lines
    while True:
        try:
            if os.path.exists(CONVO_TODAY):
                size = os.path.getsize(CONVO_TODAY)
                if size < last_size:                      # file rolled to a new day
                    last_size = 0
                    _emit("\n--- new session ---\n\n")
                if size > last_size:
                    with open(CONVO_TODAY, encoding="utf-8", errors="ignore") as f:
                        f.seek(last_size)
                        _emit(f.read())
                    last_size = size
        except Exception:
            pass
        time.sleep(0.6)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
