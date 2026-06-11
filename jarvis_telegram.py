"""Jarvis Telegram bridge — text OR voice Jarvis from your phone.
Features: text chat, voice-note in/out, screenshot-to-phone, battery alerts.
Reads TELEGRAM_BOT_TOKEN from env or User registry."""
import os, sys, time, tempfile, subprocess, threading
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import winreg
def _reg(name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return winreg.QueryValueEx(k, name)[0]
    except Exception:
        return None

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN") or _reg("TELEGRAM_BOT_TOKEN")
if not TOKEN:
    print("No TELEGRAM_BOT_TOKEN set. Get one from @BotFather, store it, then rerun.")
    sys.exit(1)

import importlib.util
spec = importlib.util.spec_from_file_location("jarvis", r"C:/Users/kitan/jarvis-public/jarvis-public\jarvis.py")
J = importlib.util.module_from_spec(spec)
spec.loader.exec_module(J)
J.IS_TELEGRAM = True   # so reload/self-repair reply with text instead of os._exit-ing the bridge
import httpx
from PIL import ImageGrab

API = f"https://api.telegram.org/bot{TOKEN}"
FILE_API = f"https://api.telegram.org/file/bot{TOKEN}"
DEEPGRAM_KEY = os.environ.get("DEEPGRAM_API_KEY") or _reg("DEEPGRAM_API_KEY")
CHAT_FILE = r"C:/Users/kitan/jarvis-public/jarvis-public\jarvis_chat.json"
import json as _json

def _load_chat_id():
    try:
        return _json.load(open(CHAT_FILE))["chat_id"]
    except Exception:
        return None

def _save_chat_id(cid):
    try:
        _json.dump({"chat_id": cid}, open(CHAT_FILE, "w"))
    except Exception:
        pass

last_chat_id = [_load_chat_id()]   # remembered across restarts

# ---------- helpers ----------
def brain_text(msg):
    try:
        result = J.think_stream(msg)
        return result if isinstance(result, str) else "".join(list(result)).strip()
    except Exception as e:
        return f"Error: {e}"

def send_text(chat_id, text):
    try:
        httpx.post(f"{API}/sendMessage", json={"chat_id": chat_id, "text": text}, timeout=15)
    except Exception as e:
        print(f"[send_text error: {e}]")

TG_LIMIT = 3800   # under Telegram's 4096 hard cap, with headroom

def _chunk(text, limit=TG_LIMIT):
    """Split one block into <=limit pieces on paragraph -> line -> word boundaries (never mid-word)."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    chunks, cur = [], ""

    def _flush():
        nonlocal cur
        if cur.strip():
            chunks.append(cur.strip())
        cur = ""

    for para in text.split("\n\n"):
        if len(para) > limit:
            _flush()
            line = ""
            for word in para.split(" "):
                if len(line) + len(word) + 1 > limit:
                    if line:
                        chunks.append(line.strip())
                    line = ""
                line += word + " "
            if line.strip():
                cur = line
            continue
        if len(cur) + len(para) + 2 > limit:
            _flush()
        cur += para + "\n\n"
    _flush()
    return chunks

def send_reply(chat_id, text):
    """Send Jarvis's reply as ONE OR MORE Telegram messages. Jarvis can force a new message with a
    line of just '---'; anything over Telegram's length cap is also split automatically, so a full
    idea is never truncated into a single cut-off message."""
    if not text or not text.strip():
        return
    parts = _re.split(r"\n\s*-{3,}\s*\n", text.strip())   # explicit, model-controlled breaks
    msgs = []
    for part in parts:
        msgs.extend(_chunk(part))
    if not msgs:
        msgs = [text.strip()]
    for i, m in enumerate(msgs):
        send_text(chat_id, m)
        if i < len(msgs) - 1:
            time.sleep(0.4)   # keep order + feel like natural successive messages

# (Telegram replies are TEXT ONLY by design — Jarvis never sends voice notes to the phone.)

def send_screenshot(chat_id):
    try:
        try:
            img = ImageGrab.grab(all_screens=True)   # both monitors
        except TypeError:
            img = ImageGrab.grab()
        p = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
        img.save(p, "PNG")
        with open(p, "rb") as f:
            httpx.post(f"{API}/sendPhoto",
                       data={"chat_id": chat_id, "caption": "Your screen, Engineer Bassam."},
                       files={"photo": ("screen.png", f, "image/png")}, timeout=30)
        os.unlink(p)
    except Exception as e:
        send_text(chat_id, f"Couldn't grab the screen: {e}")

def send_document(chat_id, path):
    """Send a file from the PC back to Telegram."""
    try:
        with open(path, "rb") as f:
            httpx.post(f"{API}/sendDocument",
                       data={"chat_id": chat_id, "caption": os.path.basename(path)},
                       files={"document": (os.path.basename(path), f)}, timeout=120)
        return True
    except Exception as e:
        send_text(chat_id, f"Couldn't send that file: {e}")
        return False

def build_watcher():
    """When a Claude Code build finishes, ping Telegram so you don't have to keep asking."""
    while True:
        try:
            if last_chat_id[0] and os.path.exists(J.BUILD_DONE_FLAG):
                try:
                    task = _json.load(open(J.BUILD_STATE_FILE, encoding="utf-8")).get("task", "your task")
                except Exception:
                    task = "your task"
                send_text(last_chat_id[0], f"✅ Build finished, Engineer Bassam: {task[:140]}")
                try:
                    os.remove(J.BUILD_DONE_FLAG)
                except Exception:
                    pass
        except Exception as e:
            print(f"[build watch error: {e}]")
        time.sleep(10)

def transcribe_voice(file_id):
    """Download a Telegram voice note and transcribe with Deepgram."""
    try:
        fp = httpx.get(f"{API}/getFile", params={"file_id": file_id}, timeout=15).json()
        path = fp["result"]["file_path"]
        audio = httpx.get(f"{FILE_API}/{path}", timeout=30).content
        stt_url = "https://api.deepgram.com/v1/listen?model=nova-2&language=en&smart_format=true"
        try:
            if hasattr(J, "_smart_stt_on") and J._smart_stt_on():
                import jarvis_smart as _st
                stt_url = _st.deepgram_url(stt_url)
        except Exception:
            pass
        r = httpx.post(stt_url,
                       headers={"Authorization": f"Token {DEEPGRAM_KEY}", "Content-Type": "audio/ogg"},
                       content=audio, timeout=30)
        return r.json()["results"]["channels"][0]["alternatives"][0]["transcript"].strip()
    except Exception as e:
        print(f"[transcribe error: {e}]")
        return ""

# ---------- battery alert watcher ----------
def battery_watcher():
    import psutil
    warned = False
    while True:
        try:
            bat = psutil.sensors_battery()
            if bat is not None and last_chat_id[0]:
                if bat.percent <= 20 and not bat.power_plugged and not warned:
                    send_text(last_chat_id[0], f"Heads up, Engineer Bassam — battery at {bat.percent:.0f}% and unplugged.")
                    warned = True
                if bat.power_plugged or bat.percent > 25:
                    warned = False
        except Exception:
            pass
        time.sleep(60)

def reminder_watcher():
    """Deliver due reminders (incl. overdue ones) to Telegram — even after a restart."""
    while True:
        try:
            if last_chat_id[0]:
                for r in J.pop_due_reminders():
                    send_text(last_chat_id[0], f"⏰ Reminder, Engineer Bassam: {r.get('message','(no detail)')}")
        except Exception as e:
            print(f"[reminder error: {e}]")
        time.sleep(15)

def send_typing(chat_id):
    """Instant 'typing...' so replies feel fast."""
    try:
        httpx.post(f"{API}/sendChatAction", json={"chat_id": chat_id, "action": "typing"}, timeout=10)
    except Exception:
        pass

import re as _re
def handle_message(msg):
    """Process ONE message in its own thread, so a slow reply never freezes the whole bot."""
    try:
        chat_id = msg.get("chat", {}).get("id")
        if not chat_id:
            return
        if last_chat_id[0] != chat_id:
            last_chat_id[0] = chat_id
            _save_chat_id(chat_id)
        text = msg.get("text", "")
        if not text and msg.get("voice"):
            text = transcribe_voice(msg["voice"]["file_id"])
            if text:
                send_text(chat_id, f"You said: {text}")
        if not text:
            return
        send_typing(chat_id)
        low = text.strip().lower()
        print(f"[{chat_id}] {text}")

        if low in ("/start", "/help"):
            send_text(chat_id, "Jarvis online, Engineer Bassam. Text or send a voice note.\n"
                      "Send an idea anytime ('I have an idea: ...') and I'll save it to your Random Ideas.\n"
                      "Also: 'screenshot', 'system status', 'check my email', 'build status',\n"
                      "'send me the file <name>', or a build: 'build me a ...' then 'go ahead'.")
            return
        if low in ("/brief", "brief", "morning brief"):
            send_text(chat_id, "Building your brief...")
            send_reply(chat_id, J.build_brief_text())
            return
        if "screenshot" in low or low in ("screen", "show me the screen", "what's on the screen"):
            send_screenshot(chat_id)
            return
        # FILE RETRIEVAL — "send me the file <name>", "get me my <name> file"
        if _re.search(r"(?i)\b(send|get|grab|fetch)\b", low) and "file" in low:
            fm = (_re.search(r"(?i)\bfile\s+(?:called\s+|named\s+|the\s+|my\s+)?(.+)$", text)
                  or _re.search(r"(?i)\b(?:the|my)\s+(.+?)\s+file\b", text))
            fname = (fm.group(1).strip(" .?'\"") if fm else "")
            if not fname:
                send_text(chat_id, "Which file, Engineer Bassam? Say 'send me the file <name>'.")
                return
            send_text(chat_id, f"Looking for '{fname}'...")
            path = J._find_file(fname)
            if path:
                send_document(chat_id, path)
            else:
                send_text(chat_id, f"Couldn't find a file matching '{fname}', Engineer Bassam.")
            return

        reply = brain_text(text)
        send_reply(chat_id, reply)
        try:
            if reply:
                J.auto_remember(text, reply)
            J.convo_log(text, reply or "")   # same daily working memory as the voice app
        except Exception:
            pass
        print(f"  -> {reply}")
    except Exception as e:
        print(f"[handle error: {e}]")
        try:
            send_text(msg.get("chat", {}).get("id"), f"Hit a snag on that one, Engineer Bassam: {e}")
        except Exception:
            pass

# ---------- main poll loop (only fetches + dispatches; never blocks on a reply) ----------
def main():
    me = httpx.get(f"{API}/getMe", timeout=15).json()
    if me.get("ok"):
        print(f"Bridge online. Bot: @{me['result']['username']}")
        try:
            J.service_log("Bridge connected", f"@{me['result']['username']}")
        except Exception:
            pass
    threading.Thread(target=battery_watcher, daemon=True).start()
    threading.Thread(target=reminder_watcher, daemon=True).start()
    threading.Thread(target=build_watcher, daemon=True).start()

    offset = None
    while True:
        try:
            params = {"timeout": 30}
            if offset:
                params["offset"] = offset
            r = httpx.get(f"{API}/getUpdates", params=params, timeout=40).json()
            for upd in r.get("result", []):
                offset = upd["update_id"] + 1   # advance FIRST so nothing is re-processed/blocks polling
                m = upd.get("message")
                if m:
                    threading.Thread(target=handle_message, args=(m,), daemon=True).start()
        except Exception as e:
            print(f"[poll error: {e}]")
            time.sleep(3)

if __name__ == "__main__":
    while True:
        try:
            main()
        except KeyboardInterrupt:
            break
        except Exception as e:
            print(f"[bridge crashed: {e}; restarting in 5s]")
            time.sleep(5)
