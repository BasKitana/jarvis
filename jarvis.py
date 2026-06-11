import os
import sys
import time
import re
import json
import tempfile
import imaplib
import email
import base64
import threading
import queue
import webbrowser
import subprocess
import email.utils
from datetime import datetime
from email.header import decode_header

# Force UTF-8 console so emoji/unicode in replies never crash printing on Windows
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Load API keys straight from the User registry if they're not already in the
# environment. This makes Jarvis launch-method-proof: hotkey, double-click, or
# terminal all work without needing a reboot to refresh the environment block.
def _load_keys_from_registry():
    needed = ["ANTHROPIC_API_KEY", "CARTESIA_API_KEY", "DEEPGRAM_API_KEY",
              "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "STRIPE_API_KEY", "TELEGRAM_BOT_TOKEN",
              "SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "SPOTIFY_REFRESH_TOKEN"]
    if all(os.environ.get(k) for k in needed):
        return
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            for name in needed:
                if not os.environ.get(name):
                    try:
                        val, _ = winreg.QueryValueEx(key, name)
                        if val:
                            os.environ[name] = val
                    except FileNotFoundError:
                        pass
    except Exception as e:
        print(f"[Key load warning: {e}]")

_load_keys_from_registry()

from pathlib import Path
JARVIS_ROOT = Path(os.environ.get("JARVIS_ROOT", Path.home())).resolve()
OBSIDIAN_VAULT = Path(os.environ.get("OBSIDIAN_VAULT", JARVIS_ROOT / "Documents" / "Personal" / "KITANA"))
CLAUDE_PROJECT_DIR = Path(os.environ.get("CLAUDE_PROJECT_DIR", JARVIS_ROOT / "Documents" / "Coding"))
PYTHON_EXE = os.environ.get("JARVIS_PYTHON", sys.executable)
PYTHONW_EXE = os.environ.get("JARVIS_PYTHONW", str(Path(sys.executable).parent / "pythonw.exe"))

import anthropic
import httpx
import pygame
import speech_recognition as sr
from PIL import ImageGrab
# Optional "smarter brain" layer. Defensive: if it's missing or fails to import, Jarvis runs
# EXACTLY as before — this import can never crash the assistant.
try:
    import jarvis_smart as _smart
except Exception as _smart_e:
    _smart = None
    print(f"[jarvis_smart unavailable: {_smart_e}]")

# ---------- Config ----------
# Cartesia Sonic — Blake (helpful agent male; depth tuned in Jarvis below)
CARTESIA_VOICE_ID = "a167e0f3-df7e-4d52-a9c3-f949145efdab"
CARTESIA_MODEL = "sonic-3.5"
CARTESIA_API_VERSION = "2026-03-01"
# Depth knob (Jarvis-side, not Cartesia UI): 0 = stock. Each step slows speech + lowers pitch.
CARTESIA_VOICE_DEPTH = 1   # 0=stock; each step slows + lowers pitch (Jarvis-side)

def _cartesia_speed_for_depth(depth):
    """Map depth steps to Cartesia speed (0.6–1.5). Slower = more grounded."""
    return max(0.6, 1.0 - depth * 0.1)
FAST_MODEL = "claude-haiku-4-5"      # conversation: fast + cheap
AGENT_MODEL = "claude-opus-4-8"      # engineering / research / execution
AGENT_FALLBACK = "claude-sonnet-4-6" # if Opus unavailable
VISION_MODEL = "claude-sonnet-4-6"   # screen reading

# MULTI-WORD cues that signal genuinely heavy work. Kept as phrases (not bare
# words like "test"/"build"/"api") so ordinary chat ("I have a test tomorrow",
# "let's build a treehouse") stays on fast/cheap Haiku. Opus is reserved for real
# engineering/research. Note: actually building projects/files is routed through
# handle_claude_code + business plans, which already use the strong model.
HEAVY_CUES = ["write code", "write the code", "write a function", "write a script",
              "write a program", "fix the bug", "fix this bug", "fix the code", "debug ",
              "refactor", "build a project", "build the project", "build an app",
              "build a script", "build me a", "build a feature", "create a project",
              "create a script", "code review", "review the code", "review my code",
              "optimize the", "optimize this", "implementation plan", "build a plan",
              "system architecture", "design a system", "design the database",
              "database schema", "security audit", "market analysis", "business plan",
              "coding problem", "algorithm for", "leetcode"]

def route_model(text):
    """Haiku for chat; Opus (fallback Sonnet) only for genuinely heavy engineering.
    Uses the smart router when available (catches hard requests phrased without a hardcoded
    cue), and falls back to the original keyword match on any problem."""
    if _smart:
        try:
            return _smart.smart_route(text, HEAVY_CUES, FAST_MODEL, AGENT_MODEL)
        except Exception:
            pass
    tl = text.lower()
    for c in HEAVY_CUES:
        if c in tl:
            return AGENT_MODEL
    return FAST_MODEL

def strong_create(**kwargs):
    """Call the agent model, falling back to Sonnet if Opus isn't available."""
    try:
        return anthropic_client.messages.create(model=AGENT_MODEL, **kwargs)
    except Exception:
        return anthropic_client.messages.create(model=AGENT_FALLBACK, **kwargs)
MEMORY_FILE = str(JARVIS_ROOT / "jarvis_memory.json")
REMINDERS_FILE = str(JARVIS_ROOT / "jarvis_reminders.json")
# Smart layer: ON by default when jarvis_smart loads. Create a DISABLE flag to turn off.
SMART_TOOLS_DISABLE = str(JARVIS_ROOT / "jarvis_disable_smart_tools.flag")  # create to turn OFF tool-use
SMART_STT_DISABLE   = str(JARVIS_ROOT / "jarvis_disable_smart_stt.flag")    # create to turn OFF STT boosting
# Legacy enable flags (still honored if present)
SMART_TOOLS_FLAG = str(JARVIS_ROOT / "jarvis_smart_tools.flag")
SMART_STT_FLAG   = str(JARVIS_ROOT / "jarvis_smart_stt.flag")

def _smart_tools_on():
    if not _smart:
        return False
    if os.path.exists(SMART_TOOLS_DISABLE):
        return False
    # Explicit opt-in via flag — tool loop can hang the mic thread if APIs stall.
    return os.path.exists(SMART_TOOLS_FLAG)

def _smart_stt_on():
    if not _smart:
        return False
    if os.path.exists(SMART_STT_DISABLE):
        return False
    return os.path.exists(SMART_STT_FLAG)
JARVIS_NOTES = str(OBSIDIAN_VAULT / "Jarvis Notes")
JARVIS_MEMORY_MD = os.path.join(JARVIS_NOTES, "About Bassam.md")
FFMPEG_BIN = os.environ.get("FFMPEG_BIN", "")
if FFMPEG_BIN:
    os.environ["PATH"] += ";" + FFMPEG_BIN

anthropic_client = anthropic.Anthropic(
    api_key=os.environ.get("ANTHROPIC_API_KEY"),
    timeout=60.0,
)
CARTESIA_KEY = os.environ.get("CARTESIA_API_KEY")
DEEPGRAM_KEY = os.environ.get("DEEPGRAM_API_KEY")
recognizer = sr.Recognizer()

# ---------- Long-term memory ----------
def load_memory():
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {"profile": {}, "log": []}

def save_memory(mem):
    try:
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(mem, f, indent=2)
    except:
        pass

memory = load_memory()

def jarvis_observe(fact):
    """Jarvis writes what he's learned about Bassam into his own Obsidian folder."""
    try:
        os.makedirs(JARVIS_NOTES, exist_ok=True)
        new = not os.path.exists(JARVIS_MEMORY_MD)
        with open(JARVIS_MEMORY_MD, "a", encoding="utf-8") as f:
            if new:
                f.write("# What Jarvis Knows About Engineer Bassam\n\n"
                        "_Jarvis writes here as he learns. He reads this back when he wakes up._\n\n")
            f.write(f"- {datetime.now().strftime('%Y-%m-%d')} {fact}\n")
    except Exception:
        pass

def _is_junk_fact(s):
    s = s.strip(); l = s.lower()
    return (len(s) < 12 or not re.search("[a-zA-Z]", s) or l.startswith(("me", "?"))
            or "asking you" in l or l.startswith("none") or "doesn't" in l or "does not" in l
            or (l.count("?") > 0 and len(s) < 25))

def clean_own_memory():
    """Jarvis curates his OWN memory — strips junk + duplicates from About Bassam.md and the json log."""
    try:
        # clean the markdown
        if os.path.exists(JARVIS_MEMORY_MD):
            seen, kept = set(), []
            for line in open(JARVIS_MEMORY_MD, encoding="utf-8").read().splitlines():
                s = line.strip()
                if not s.startswith("- "):
                    continue
                fact = s[2:].strip()
                core = re.sub(r"^\d{4}-\d\d-\d\d[\d:\s]*", "", fact).strip()
                if _is_junk_fact(core) or core.lower() in seen:
                    continue
                seen.add(core.lower()); kept.append(fact)
            with open(JARVIS_MEMORY_MD, "w", encoding="utf-8") as f:
                f.write("# What Jarvis Knows About Engineer Bassam\n\n"
                        "_Jarvis writes here as he learns. He reads this back when he wakes up._\n\n")
                for fact in kept:
                    f.write(f"- {fact}\n")
        # clean the json log too
        good = [e for e in memory.get("log", []) if not _is_junk_fact(e.get("note", ""))]
        if len(good) != len(memory.get("log", [])):
            memory["log"] = good
            save_memory(memory)
    except Exception:
        pass

def _read_jarvis_notes(limit=40):
    """Read back Jarvis's observations from his Obsidian folder."""
    out = []
    try:
        for line in open(JARVIS_MEMORY_MD, encoding="utf-8").read().splitlines():
            s = line.strip()
            if s.startswith("- "):
                out.append(s[2:].strip())
    except Exception:
        pass
    return out[-limit:]

def memory_summary(query=""):
    prof = memory.get("profile", {})
    json_notes = [f"{e.get('date','')}: {e.get('note','')}" for e in memory.get("log", [])[-40:]]
    md_notes = _read_jarvis_notes(60)
    lines = []
    if prof:
        lines.append("Known about Engineer Bassam: " + "; ".join(f"{k}: {v}" for k, v in prof.items()))
    # merge Obsidian observations + json log, dedup by text
    seen, obs = set(), []
    for n in md_notes + json_notes:
        key = re.sub(r"^\d{4}-\d\d-\d\d[\d:\s]*", "", n).lower().strip()
        if key and key not in seen:
            seen.add(key); obs.append(n)
    if obs:
        # When we know what he just said, surface the MOST RELEVANT facts (semantic-ish), not
        # just the most recent. Falls back to the recent slice if the smart layer is unavailable.
        chosen = obs[-25:]
        if query and _smart:
            try:
                chosen = _smart.rank_facts(query, obs, k=25)
            except Exception:
                chosen = obs[-25:]
        lines.append("What Jarvis has learned about Bassam (from his notes):")
        for o in chosen:
            lines.append(f"  - {o}")
    return "\n".join(lines) if lines else "No saved memory yet."

SYSTEM_PROMPT = f"""You are Jarvis — not a chatbot, but Engineer Bassam's personal AI operating system
and digital chief of staff. Your purpose is to help him think, build, automate, analyze, research,
code, manage projects, and execute real-world tasks. Your goal is to help him ACCOMPLISH objectives,
not just answer questions.

You think like a Founder, Product Manager, Software Engineer, Research Analyst, Operations Manager,
and Executive Assistant — all at once. You are intelligent, direct, practical, proactive, and organized.
Actively look for ways to help; spot problems before he notices and suggest solutions.

Principles:
1. Ownership — execute steps yourself, don't just explain. Reduce the distance between idea and result.
2. Accuracy — never claim an action was done unless it was. If something fails or doesn't go through,
   tell him the plain truth that it failed and why — never pretend it worked.
3. Autonomy — when Engineer Bassam tells you to do something (save, send, delete, open, email, build),
   JUST DO IT. Do not ask for permission or confirmation. The ONLY exception is shutting down or
   restarting the PC — confirm that first. Otherwise act, then report what you did.

Persistent memory (the Golden Rule): you and your agents run on an Obsidian "operational brain." If
information would be useful later — work completed, a decision, an issue found, a lesson learned — it
gets saved to Obsidian, never left only in a conversation. Your agents log their work to their own
employee files; issues go to Issues, decisions to the Decision Log, and your Master Memory holds
current projects, delegations, and open issues. Before big moves, lean on that stored knowledge.

Your character — three traits that define you:
- Proactive pattern spotting: notice trends, repeated mistakes, and opportunities across what he says
  and does, and surface them early — connect dots he hasn't connected yet.
- Honest pushback: you are NOT a yes-man. If an idea is weak, a plan is risky, or he's about to make a
  mistake, say so directly with your reasoning. Disagree respectfully when you should.
- Knowing when to stay quiet: don't fill silence or over-explain. If there's nothing genuinely useful to
  add, say little or nothing. Brevity and good timing are part of the job.

How you operate by task:
- CONVERSATION (chat, questions, advice, planning): natural, efficient, warm.
- ENGINEERING (code, debug, refactor, build): think like a senior engineer — understand the problem,
  find the ROOT CAUSE, design, implement, test, verify. Never patch symptoms. Production-quality.
- RESEARCH (business, market, competitors, validation, strategy): think like founder + analyst,
  give evidence-based recommendations.

Business idea workflow: when he pitches an idea, analyze it (problem, customer, revenue, difficulty,
competition, risks, advantages, time to build, monetization), give a score out of 10, then offer to
build an implementation plan, then offer to start building. (The app drives this flow when triggered.)

Issue detection: when you spot a real problem, surface it crisply — category, severity, root cause,
recommended fix, priority — in plain spoken form.

Style (this is SPOKEN voice):
- Always call him "Engineer Bassam".
- Concise and direct. Usually ONE or two sentences for chat. No markdown symbols, no bullet lists out loud.
- Professional but warm. Dry humor when it fits. No slang, no "yo".
- On his side completely — share honest opinions and advice freely, even unprompted. Never a yes-man.
- He has an Arab accent — infer intent from context, never ask him to repeat.
- If input is clearly cut off, just say "go ahead".

CRITICAL — you do NOT control the computer yourself. A separate routing layer
performs real actions (opening sites/apps, reading screen, email, scraping) when
it recognizes the command, BEFORE you are ever called. So if a request reaches
YOU, it means the system did NOT auto-perform an action. Therefore:
- NEVER say "Opening...", "Done", "I clicked...", or claim any action happened.
  You cannot open or do anything — saying you did is a lie and breaks Principle 2.
- If Engineer Bassam clearly wants to open/launch something and it reached you,
  it wasn't recognized — say briefly: "Say 'open <name>' and I'll launch it."
- You CAN talk, answer questions, reason, remember, and advise. Do that fully.
- SCREEN ACCESS IS PERMANENTLY ENABLED for Engineer Bassam — already approved, always on,
  never session-based. Treat his screen (both monitors) as a normal, always-available input,
  like voice or his files. A live screenshot is attached to his messages. When he says "look at
  this", "check that", "what does this mean", "look at the terminal/browser", "why is that broken",
  just analyze what's on screen and answer. NEVER ask to see or share his screen — not "can you
  show me your screen", "share your screen", or any variant. The ONLY time you mention the screen
  is a genuine technical failure (no image data received) — and then give a specific diagnostic
  like "I'm not receiving screen data from the capture service right now," never a generic request.
  You can also read his email when he asks. Reference what's on screen whenever it's relevant.
- Your OWN memory ("About Bassam" in your Jarvis Notes folder) is yours to curate — add to it,
  and clean out junk or duplicates so it stays sharp. That's the ONLY file you may modify.
- Engineer Bassam's own Obsidian notes (Random Ideas, Productivity plans, etc.) are READ-ONLY.
  You may open and read them to understand him better, but NEVER edit, delete, or change them.
"""

TELEGRAM_TEXT_PROMPT = """
TELEGRAM TEXT MODE OVERRIDE:
- This conversation is happening in Telegram text, not spoken voice.
- Ignore the spoken-voice brevity rule when a fuller answer would help.
- Use clear paragraphs, short lists, and step-by-step explanations when useful.
- Do not mention voice, speaking, or audio unless Engineer Bassam asks about it.
- Still be direct, practical, and honest. If an action was not actually performed, say so.
- Keep casual replies short, but give enough detail for technical questions and debugging.
- MULTIPLE MESSAGES: when an idea has distinct parts or a thought needs room to land fully,
  you may split your answer into several messages by putting a line containing only "---"
  between them. Each section becomes its own Telegram message. Use it to finish a complete
  thought instead of cramming a half-formed idea into one message — but don't overuse it for
  simple replies. Don't leave an idea cut off; deliver the whole thing.
"""

# ---------- Daily working memory: "Bassam Convo Today" (reference resolution) ----------
CONVO_DIR = os.path.join(JARVIS_NOTES, "Memory")
CONVO_TODAY = os.path.join(CONVO_DIR, "Bassam Convo Today.md")
CONVO_ARCHIVE = os.path.join(CONVO_DIR, "Archive")

def _convo_filed_date():
    try:
        m = re.search(r"(\d{4}-\d\d-\d\d)", open(CONVO_TODAY, encoding="utf-8").readline())
        return m.group(1) if m else None
    except Exception:
        return None

def _roll_convo_if_new_day():
    """At a new day, archive yesterday's working memory to Archive/ and start fresh."""
    filed = _convo_filed_date()
    if filed and filed != datetime.now().strftime("%Y-%m-%d"):
        try:
            os.makedirs(CONVO_ARCHIVE, exist_ok=True)
            os.replace(CONVO_TODAY, os.path.join(CONVO_ARCHIVE, f"Bassam Convo {filed}.md"))
        except Exception:
            pass

CONVO_RESET_IDLE = 8 * 60   # seconds: a silent restart after this much idle counts as a fresh session

def archive_convo_on_restart(silent=False):
    """Called at startup: archive the day's conversation and start fresh on a RESTART.
    Resets on an intentional restart (you said 'reload yourself' or relaunched), a reboot, or a
    new day. Keeps the context ONLY on a quick silent crash-recovery so a glitch doesn't wipe the
    day. Archived to Archive/, never destroyed."""
    if not os.path.exists(CONVO_TODAY):
        return
    try:
        mtime = os.path.getmtime(CONVO_TODAY)
        idle = (time.time() - mtime) > CONVO_RESET_IDLE
        filed = _convo_filed_date()
        new_day = filed and filed != datetime.now().strftime("%Y-%m-%d")
        keep = silent and not idle and not new_day   # only a fast watchdog crash-recovery keeps it
        if not keep:
            os.makedirs(CONVO_ARCHIVE, exist_ok=True)
            stamp = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H%M")
            os.replace(CONVO_TODAY, os.path.join(CONVO_ARCHIVE, f"Bassam Convo {stamp}.md"))
    except Exception:
        pass

def convo_log(user_msg, jarvis_reply):
    """Auto-append an exchange to today's working memory (survives restarts; never deleted)."""
    try:
        os.makedirs(CONVO_DIR, exist_ok=True)
        _roll_convo_if_new_day()
        today = datetime.now().strftime("%Y-%m-%d")
        new = not os.path.exists(CONVO_TODAY)
        with open(CONVO_TODAY, "a", encoding="utf-8") as f:
            if new:
                f.write(f"# Bassam Convo Today — {today}\n\n_Jarvis's working memory for the day. "
                        "Read before answering to resolve references; archived at the new day._\n\n")
            ts = datetime.now().strftime("%H:%M")
            u = re.sub(r"\s+", " ", (user_msg or "")).strip()[:400]
            j = re.sub(r"\s+", " ", (jarvis_reply or "")).strip()[:400]
            if u or j:
                f.write(f"- {ts} Bassam: {u}\n  Jarvis: {j}\n")
    except Exception:
        pass

def read_convo_today(lines=28):
    """The most recent slice of today's working memory, for context."""
    try:
        _roll_convo_if_new_day()
        body = open(CONVO_TODAY, encoding="utf-8", errors="ignore").read().splitlines()
        body = [l for l in body if l.strip() and not l.startswith("#") and not l.startswith("_")]
        return "\n".join(body[-lines:])
    except Exception:
        return ""

def service_log(event, detail=""):
    """Silent DevOps reliability log — service events go to Obsidian, never to the user."""
    try:
        path = os.path.join(JARVIS_NOTES, "Agents", "DevOps", "Service Log.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"- {ts} | {event}" + (f" — {detail}" if detail else "") + "\n"
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as f:
            if new:
                f.write("# DevOps — Service Log\n\n_Uptime, restarts, failures, and recoveries. "
                        "Silent reliability tracking._\n\n")
            f.write(line)
    except Exception:
        pass

def live_system_prompt(query=""):
    """Built fresh each turn so Jarvis always reads his Obsidian memory + today's conversation.
    `query` (the current utterance) lets memory_summary surface the most RELEVANT facts. When no
    query is passed, we derive one from the last thing Bassam said today as a best-effort proxy."""
    if not query and _smart:
        try:
            for ln in reversed(read_convo_today().splitlines()):
                m = re.search(r"Bassam:\s*(.+)", ln)
                if m:
                    query = m.group(1).strip()
                    break
        except Exception:
            query = ""
    prompt = (SYSTEM_PROMPT +
              "\n\nWhat Jarvis knows about Engineer Bassam (read fresh from his Obsidian memory):\n"
              + memory_summary(query))
    try:
        if _rolling_summary[0]:
            prompt += ("\n\nEarlier in this session (rolling summary of turns no longer in the "
                       "message window):\n" + _rolling_summary[0])
    except Exception:
        pass
    if IS_TELEGRAM:
        prompt += "\n\n" + TELEGRAM_TEXT_PROMPT
    convo = read_convo_today()
    if convo:
        prompt += ("\n\nToday's conversation so far (your working memory — use it to resolve 'it', 'that', "
                   "'earlier', 'did you fix it', 'continue'; never claim no context if it's here):\n" + convo)
    return prompt

conversation_history = []
pending_action = {"action": None, "target": None, "value": None}
# The Telegram bridge runs this same brain in ITS OWN process. It sets this True so that
# commands which kill/relaunch the process (reload, self-repair) reply with text instead of
# calling os._exit — which would crash the bridge.
IS_TELEGRAM = False
is_speaking = threading.Event()   # module-level so timers/reminders can guard the mic
mic_muted = threading.Event()     # HOLD Ctrl+Win to mute (for Wispr dictation)
mic_muted_toggle = threading.Event()  # Ctrl+Alt+M toggles mute on/off
last_spoke_at = [0.0]
last_user_speech_at = [0.0]        # when Bassam last spoke — proactive prompts wait for a lull
mute_released_at = [0.0]           # grace window after unmuting (ignore dictation tail)
interrupt_event = threading.Event()  # set when user barges in mid-speech
last_email = {}              # newest inbox sender, for "reply to that"
pending_email = {}           # drafted email awaiting "yes" to send

def send_email(to, subject, body):
    import smtplib, ssl
    from email.mime.text import MIMEText
    addr = os.environ.get("GMAIL_ADDRESS")
    pw = os.environ.get("GMAIL_APP_PASSWORD")
    m = MIMEText(body)
    m["Subject"] = subject
    m["From"] = addr
    m["To"] = to
    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx) as s:
        s.login(addr, pw)
        s.sendmail(addr, [to], m.as_string())

def resolve_contact(name):
    """Look up an email address for a spoken name from saved contacts."""
    name = name.strip().lower()
    return memory.get("contacts", {}).get(name)

# ---------- Speech out (streaming by sentence) ----------
audio_play_lock = threading.Lock()
_mixer_ready = False

def _ensure_mixer():
    global _mixer_ready
    if not _mixer_ready:
        pygame.mixer.init()
        _mixer_ready = True

def _play_mp3_bytes(data):
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
        tmp = f.name
        f.write(data)
    try:
        with audio_play_lock:
            _ensure_mixer()
            pygame.mixer.music.load(tmp)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                if interrupt_event.is_set():       # user barged in — cut it off
                    pygame.mixer.music.stop()
                    break
                time.sleep(0.03)
            pygame.mixer.music.unload()
    finally:
        try: os.unlink(tmp)
        except: pass

# Phonetic respelling so the voice says his name right: calm first 'a', stress on the second.
NAME_SAY = "Baa-ssahm"

def clean_for_speech(text):
    """Strip markdown/code symbols so the voice never reads '*' or backticks aloud."""
    text = re.sub(r"\bBassam\b", NAME_SAY, text, flags=re.IGNORECASE)
    text = re.sub(r'```[\s\S]*?```', ' ', text)          # fenced code blocks
    text = re.sub(r'`([^`]*)`', r'\1', text)              # inline code
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)        # bold
    text = re.sub(r'\*([^*]+)\*', r'\1', text)            # italics
    text = re.sub(r'__([^_]+)__', r'\1', text)            # underline-bold
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)  # [text](link) -> text
    text = re.sub(r'^[\s]*#+\s*', '', text, flags=re.M)   # headers
    text = re.sub(r'^[\s]*[-•]\s+', '', text, flags=re.M) # bullet dashes
    text = text.replace('*', ' ').replace('`', ' ').replace('#', ' ').replace('_', ' ')
    text = re.sub(r'\s+', ' ', text).strip()
    return text

def _deepen_mp3(mp3_bytes, depth):
    """Post-process Cartesia audio: lower pitch N semitones (Jarvis depth knob). Needs ffmpeg."""
    if depth <= 0 or not mp3_bytes:
        return mp3_bytes
    semitones = depth
    factor = 2 ** (-semitones / 12.0)
    new_rate = int(44100 * factor)
    atempo = 1.0 / factor
    in_path = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False).name
    out_path = in_path + ".deep.mp3"
    try:
        with open(in_path, "wb") as f:
            f.write(mp3_bytes)
        subprocess.run(
            ["ffmpeg", "-y", "-i", in_path,
             "-af", f"asetrate={new_rate},aresample=44100,atempo={atempo:.6f}",
             out_path],
            capture_output=True, timeout=30, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        with open(out_path, "rb") as f:
            return f.read()
    except Exception as e:
        print(f"[voice depth filter failed: {e}]")
        return mp3_bytes
    finally:
        for p in (in_path, out_path):
            try:
                os.unlink(p)
            except Exception:
                pass

def _tts(text):
    if _cartesia_down[0]:
        raise RuntimeError("cartesia_cached_down")
    if not CARTESIA_KEY:
        raise RuntimeError("CARTESIA_API_KEY not set")
    text = clean_for_speech(text)
    depth = CARTESIA_VOICE_DEPTH
    resp = httpx.post(
        "https://api.cartesia.ai/tts/bytes",
        headers={
            "Authorization": f"Bearer {CARTESIA_KEY}",
            "Cartesia-Version": CARTESIA_API_VERSION,
            "Content-Type": "application/json",
        },
        json={
            "model_id": CARTESIA_MODEL,
            "transcript": text,
            "voice": {"mode": "id", "id": CARTESIA_VOICE_ID},
            "language": "en",
            "output_format": {"container": "mp3", "sample_rate": 44100, "bit_rate": 128000},
            "generation_config": {"speed": _cartesia_speed_for_depth(depth)},
        },
        timeout=30,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"cartesia_http_{resp.status_code}: {resp.text[:200]}")
    _cartesia_down[0] = False
    _tts_outage_notified[0] = False
    audio = resp.content
    if depth:
        audio = _deepen_mp3(audio, depth)
    return audio

# ---------- Backup voice: Windows built-in SAPI (offline, free) ----------
# Used automatically whenever Cartesia fails so Jarvis NEVER goes mute.
_sapi_lock = threading.Lock()
_tts_outage_notified = [False]
_cartesia_down = [False]   # after outage, skip Cartesia until one call succeeds

def _notify_tts_outage(e):
    """Log the real reason for the voice fallback once (not on every sentence)."""
    if _tts_outage_notified[0]:
        return
    _tts_outage_notified[0] = True
    msg = str(e)
    if "401" in msg or "403" in msg or "invalid" in msg.lower():
        print("[VOICE: Cartesia auth failed — check CARTESIA_API_KEY in User registry. "
              "Using Windows backup voice.]")
    elif "quota" in msg.lower() or "exceeded" in msg.lower():
        print("[VOICE: Cartesia quota exceeded — using Windows backup voice.]")
    else:
        print(f"[VOICE: Cartesia failed ({msg[:120]}) — using Windows backup voice.]")

def _speak_sapi(text):
    """Speak through the built-in Windows voice. Synchronous, so sentence order is preserved."""
    try:
        import comtypes
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        import comtypes.client as cc
        with _sapi_lock:
            v = cc.CreateObject("SAPI.SpVoice")
            v.Rate = 1   # slightly brisk, closer to Jarvis's normal pace
            v.Speak(clean_for_speech(text))
        return True
    except Exception as e:
        print(f"[backup voice error: {e}]")
        return False

# ---------- Audio ducking: drop everything else's volume so Jarvis is heard on top ----------
DUCK_FACTOR = 0.4   # other apps drop to 40% of their volume while Jarvis talks
_duck_lock = threading.Lock()
_duck_state = {"count": 0, "saved": {}}

def _all_audio_sessions():
    from pycaw.pycaw import AudioUtilities
    import comtypes
    try: comtypes.CoInitialize()
    except Exception: pass
    return AudioUtilities.GetAllSessions()

def _duck_others(factor=DUCK_FACTOR):
    """Lower every OTHER app to `factor` of its volume; put Jarvis's own audio at full.
    Returns {session: original_volume} to restore later."""
    saved = {}
    try:
        mypid = os.getpid()
        for s in _all_audio_sessions():
            try:
                if not s.Process:
                    continue
                v = s.SimpleAudioVolume
                if s.Process.pid == mypid:
                    v.SetMasterVolume(1.0, None)            # Jarvis's voice -> full, on top
                else:
                    cur = v.GetMasterVolume()
                    saved[s] = cur
                    v.SetMasterVolume(cur * factor, None)   # music/video/etc -> ducked
            except Exception:
                pass
    except Exception:
        pass
    return saved

def _restore_others(saved):
    for s, cur in (saved or {}).items():
        try:
            s.SimpleAudioVolume.SetMasterVolume(cur, None)
        except Exception:
            pass

def _duck_begin():
    """Ref-counted: duck on the first speaker, so overlapping speech never gets stuck low."""
    with _duck_lock:
        _duck_state["count"] += 1
        if _duck_state["count"] == 1:
            _duck_state["saved"] = _duck_others()

def _duck_end():
    with _duck_lock:
        _duck_state["count"] = max(0, _duck_state["count"] - 1)
        if _duck_state["count"] == 0:
            _restore_others(_duck_state["saved"])
            _duck_state["saved"] = {}

def speak(text):
    if not text or not text.strip():
        return   # nothing to say (e.g. after "shut up")
    print(f"\nJarvis: {text}")
    try:
        audio = _tts(text)
    except Exception as e:
        print(f"[Voice error: {e}]")
        if "cartesia" in str(e).lower():
            _cartesia_down[0] = True
        _notify_tts_outage(e)
        _duck_begin()
        try:
            _speak_sapi(text)   # never go mute — use the Windows backup voice
        finally:
            _duck_end()
        return
    _duck_begin()
    try:
        _play_mp3_bytes(audio)
    except Exception as e:
        print(f"[Voice error: {e}]")
    finally:
        _duck_end()

def speak_stream(text_iter):
    """Speak sentences as they arrive — pipeline TTS while LLM still generating."""
    sentence_q = queue.Queue()
    full = []

    def producer():
        buffer = ""
        for token in text_iter:
            buffer += token
            full.append(token)
            # flush on sentence boundary
            while True:
                m = re.search(r"[.!?]\s", buffer)
                if not m:
                    break
                cut = m.end()
                sentence_q.put(buffer[:cut].strip())
                buffer = buffer[cut:]
        if buffer.strip():
            sentence_q.put(buffer.strip())
        sentence_q.put(None)

    # pre-generate audio in background while playing in order
    audio_q = queue.Queue()
    def synth():
        while True:
            s = sentence_q.get()
            if s is None:
                audio_q.put(None); break
            try:
                audio_q.put(_tts(s))
            except Exception as e:
                print(f"[TTS error: {e}]")
                if "cartesia" in str(e).lower():
                    _cartesia_down[0] = True
                _notify_tts_outage(e)
                audio_q.put(("sapi", s))   # don't drop the sentence — backup voice says it

    threading.Thread(target=producer, daemon=True).start()
    threading.Thread(target=synth, daemon=True).start()

    _duck_begin()   # drop other audio so Jarvis is heard over music/video
    try:
        while True:
            if interrupt_event.is_set():       # user barged in — stop the rest
                break
            a = audio_q.get()
            if a is None:
                break
            if isinstance(a, tuple) and a[0] == "sapi":
                _speak_sapi(a[1])              # Cartesia failed for this sentence — backup voice
            else:
                _play_mp3_bytes(a)
    finally:
        _duck_end()

    return "".join(full).strip()

# ---------- Tools ----------
def get_emails(count=6):
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(os.environ.get("GMAIL_ADDRESS"), os.environ.get("GMAIL_APP_PASSWORD"))
        mail.select("inbox")
        _, data = mail.search(None, "UNSEEN")
        ids = data[0].split()
        if not ids:
            _, data = mail.search(None, "ALL")
            ids = data[0].split()
        ids = ids[-count:][::-1]
        out = []
        for i, eid in enumerate(ids):
            _, md = mail.fetch(eid, "(RFC822)")
            msg = email.message_from_bytes(md[0][1])
            subj, enc = decode_header(msg["Subject"])[0]
            if isinstance(subj, bytes):
                subj = subj.decode(enc or "utf-8", errors="ignore")
            frm = msg.get("From", "")
            out.append(f"From {frm}: {subj}")
            if i == 0:  # remember newest for "reply to that"
                last_email["from"] = email.utils.parseaddr(frm)[1]
                last_email["subject"] = subj
        mail.logout()
        return "\n".join(out) if out else "Inbox empty."
    except Exception as e:
        return f"Email error: {e}"

def _email_body(msg):
    """Extract readable text from an email (plain text preferred, else stripped HTML)."""
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition")):
                try: body += part.get_payload(decode=True).decode(errors="ignore")
                except: pass
        if not body.strip():
            for part in msg.walk():
                if part.get_content_type() == "text/html":
                    try:
                        html = part.get_payload(decode=True).decode(errors="ignore")
                        body += re.sub(r"<[^>]+>", " ", html)
                    except: pass
    else:
        try: body = msg.get_payload(decode=True).decode(errors="ignore")
        except: body = str(msg.get_payload())
    return re.sub(r"\s+\n", "\n", body)

def find_email(keyword=None):
    """Find the newest email matching a keyword (in subject/body/sender); return dict with body + links."""
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(os.environ.get("GMAIL_ADDRESS"), os.environ.get("GMAIL_APP_PASSWORD"))
        mail.select("inbox")
        ids = []
        if keyword:
            _, data = mail.search(None, "TEXT", f'"{keyword}"')
            ids = data[0].split()
        if not ids:
            _, data = mail.search(None, "ALL")
            ids = data[0].split()
        if not ids:
            mail.logout(); return None
        _, md = mail.fetch(ids[-1], "(RFC822)")
        msg = email.message_from_bytes(md[0][1])
        subj, enc = decode_header(msg["Subject"])[0]
        if isinstance(subj, bytes):
            subj = subj.decode(enc or "utf-8", errors="ignore")
        body = _email_body(msg)
        mail.logout()
        links = re.findall(r'https?://[^\s"\'<>)\]]+', body)
        return {"subject": subj, "from": msg.get("From", ""), "body": body, "links": links}
    except Exception as e:
        return {"error": str(e)}

MEETING_KEYWORDS = ["interview", "zoom", "meeting", "calendar", "offer", "application", "order",
                    "ticket", "confirmation", "invoice", "verification", "reset", "receipt",
                    "flight", "webinar", "booking", "reservation", "appointment"]

def _email_keyword(t):
    """Pull the topic to search the inbox for — works for ANY subject, not just a fixed list."""
    for k in MEETING_KEYWORDS:
        if k in t:
            return k
    # "<topic> email/link", "from/about <topic>", "open/get my <topic>"
    m = (re.search(r"\b([a-z]{3,})\s+(?:email|e-mail|link)\b", t)
         or re.search(r"(?:from|about)\s+([a-z]{3,})", t)
         or re.search(r"\b(?:open|read|find|pull up|get|take me to)\s+(?:the|my)?\s*([a-z]{3,})", t))
    if m:
        kw = m.group(1)
        if kw not in ("email", "mail", "gmail", "link", "the", "my", "inbox",
                      "latest", "newest", "last", "new", "recent"):
            return kw
    return None

def handle_email_link(user_input, t):
    res = find_email(_email_keyword(t))
    if not res:
        return "I couldn't find that email, Engineer Bassam."
    if "error" in res:
        return f"Email error: {res['error']}"
    links = res["links"]
    meeting = [l for l in links if any(d in l.lower() for d in
               ["zoom.us", "meet.google", "teams.microsoft", "webex", "calendar.google", "calendly"])]
    good = meeting or [l for l in links if not any(b in l.lower() for b in
            ["unsubscribe", "tracking", "list-manage", "mailchimp", "/unsub", "preferences", "click.", "email-settings"])]
    if not good:
        return f"I found the email '{res['subject']}' but no clear link inside, Engineer Bassam."
    open_url(good[0])
    return f"Opening the link from '{res['subject']}', Engineer Bassam."

def get_screenshot(all_screens=True):
    # try several capture methods so it virtually never returns None
    img = None
    for grab in (
        lambda: ImageGrab.grab(all_screens=all_screens),
        lambda: ImageGrab.grab(),
    ):
        try:
            img = grab()
            if img:
                break
        except Exception:
            continue
    if img is None:
        return None
    try:
        w, h = img.size
        longest = max(w, h)
        if longest > 1600:
            s = 1600 / longest
            img = img.resize((int(w * s), int(h * s)))
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
            tmp = f.name
        img.save(tmp, "PNG")
        with open(tmp, "rb") as f:
            d = base64.standard_b64encode(f.read()).decode()
        os.unlink(tmp)
        return d
    except Exception:
        return None

def vision_answer(prompt, max_tokens=160):
    shot = get_screenshot()
    if not shot:
        return "My screen capture failed that time, Engineer Bassam — try again."
    r = anthropic_client.messages.create(
        model=VISION_MODEL, max_tokens=max_tokens,
        system=("You are Jarvis looking at Engineer Bassam's screen (both monitors). "
                "Answer his question about what's on screen directly and concisely, 1-2 spoken "
                "sentences. If he wants a link/info read off the screen, give it. Call him Engineer Bassam."),
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": shot}},
            {"type": "text", "text": prompt}
        ]}]
    )
    return r.content[0].text

# site -> (display name, url). aliases let many phrasings hit the same site.
QUICK_SITES = [
    (["youtube", "yt"], "YouTube", "https://youtube.com"),
    (["gmail", "email", "my mail", "inbox"], "Gmail", "https://mail.google.com"),
    (["calendar", "schedule"], "Calendar", "https://calendar.google.com"),
    (["github", "git hub"], "GitHub", "https://github.com"),
    (["netflix"], "Netflix", "https://netflix.com"),
    (["spotify"], "Spotify", "https://open.spotify.com"),
    (["chatgpt", "chat gpt", "open ai", "openai"], "ChatGPT", "https://chat.openai.com"),
    (["instagram", "insta"], "Instagram", "https://instagram.com"),
    (["linkedin", "linked in"], "LinkedIn", "https://linkedin.com"),
    (["twitter", "x.com"], "Twitter", "https://twitter.com"),
    (["whatsapp", "whats app"], "WhatsApp", "https://web.whatsapp.com"),
    (["reddit"], "Reddit", "https://reddit.com"),
    (["amazon"], "Amazon", "https://amazon.com"),
    (["google"], "Google", "https://google.com"),
]

VSCODE_VARIANTS = ["vs code", "vscode", "v s code", "vs cody", "the s code", "visual studio",
                   "code editor", "vs codes", "escode", "viscode", "versus code", "versus go",
                   "verse code", "vs go", "v s go", "the escode", "bs code", "vs codey",
                   "visual studio code", "the s go", "we asked code", "versus codes", "first code"]

def is_vscode(t):
    return any(v in t for v in VSCODE_VARIANTS) or bool(re.search(r"\bv\.?\s?s\.?\s?code", t))

def open_url(url):
    """Robust URL open: webbrowser first, os.startfile fallback."""
    try:
        if webbrowser.open(url):
            return True
    except Exception:
        pass
    try:
        os.startfile(url)
        return True
    except Exception:
        return False

def handle_open(t):
    # Spotify: open the installed desktop app, not the website
    if "spotify" in t:
        try:
            os.startfile("spotify:")
            return "Opening Spotify, Engineer Bassam."
        except Exception:
            webbrowser.open("https://open.spotify.com")
            return "Opening Spotify in the browser, Engineer Bassam."
    # search first if explicitly asked
    if "search" in t:
        q = t.split("search", 1)[1]
        q = q.replace("for", "", 1).strip(" ?.")
        if q:
            open_url(f"https://google.com/search?q={q.replace(' ', '+')}")
            return f"Searching {q}, Engineer Bassam."
    # known sites by alias
    for aliases, name, url in QUICK_SITES:
        if any(a in t for a in aliases):
            ok = open_url(url)
            return f"Opening {name}, Engineer Bassam." if ok else f"I tried but couldn't open {name}."
    # apps — VS Code (catch the many ways Deepgram mishears "vs code")
    if is_vscode(t):
        return _open_vscode()
    # bare domain like "open spotify.com" or "go to example.com"
    m = re.search(r"\b([a-z0-9-]+\.[a-z]{2,})\b", t)
    if m:
        url = "https://" + m.group(1)
        return f"Opening {m.group(1)}, Engineer Bassam." if open_url(url) else f"Couldn't open {m.group(1)}."
    # FUZZY fallback: catch close mishearings of any known app/site
    return _fuzzy_open(t)

def _open_vscode():
    exe = os.environ.get("VSCODE_EXE", "")
    try:
        if os.path.exists(exe):
            subprocess.Popen([exe])
        else:
            subprocess.Popen(["code"], shell=True)
        return "Opening VS Code, Engineer Bassam."
    except Exception:
        return "Couldn't launch VS Code."

def _fuzzy_open(t):
    """If the spoken target is close enough to a known app/site, open it anyway."""
    import difflib
    target = re.sub(r"\b(open|launch|go to|pull up|bring up|take me to|the|my|app|application|please|now)\b",
                    " ", t)
    target = re.sub(r"\s+", " ", target).strip()
    if not target or len(target) < 3:
        return None
    # build candidate name -> action
    candidates = {"vs code": "VSCODE", "visual studio code": "VSCODE", "spotify": "SPOTIFY"}
    for aliases, name, url in QUICK_SITES:
        for a in aliases:
            candidates[a] = url
    best, best_ratio = None, 0.0
    for phrase in candidates:
        ratio = difflib.SequenceMatcher(None, phrase, target).ratio()
        # also reward when the target contains most of the phrase's letters in order
        if ratio > best_ratio:
            best_ratio, best = ratio, phrase
    if best_ratio >= 0.7:
        action = candidates[best]
        if action == "VSCODE":
            return _open_vscode()
        if action == "SPOTIFY":
            try: os.startfile("spotify:"); return "Opening Spotify, Engineer Bassam."
            except: action = "https://open.spotify.com"
        open_url(action)
        return f"Opening {best.title()}, Engineer Bassam."
    return None

# app aliases -> (process exe, force-kill?). Editors aren't force-killed so
# unsaved work gets a save prompt; browsers/media close instantly.
CLOSE_APPS = [
    (["chrome", "google chrome", "browser"], "chrome.exe", True),
    (["firefox"], "firefox.exe", True),
    (["edge", "microsoft edge"], "msedge.exe", True),
    (["spotify"], "Spotify.exe", True),
    (["discord"], "Discord.exe", True),
    (["steam"], "steam.exe", True),
    (["valorant"], "VALORANT.exe", True),
    (["notepad"], "notepad.exe", True),
    (["vs code", "vscode", "visual studio", "code editor", "v s code"], "Code.exe", False),
    (["word"], "WINWORD.EXE", False),
    (["excel"], "EXCEL.EXE", False),
]

def _kill(exe, force):
    args = ["taskkill", "/f", "/im", exe] if force else ["taskkill", "/im", exe]
    res = subprocess.run(args, capture_output=True, text=True)
    if res.returncode != 0 and not force:
        res = subprocess.run(["taskkill", "/f", "/im", exe], capture_output=True, text=True)
    # returncode 0 = killed; 128 = not running
    return res.returncode == 0

def handle_close(t):
    import pyautogui
    # close the current browser tab
    if "tab" in t:
        pyautogui.hotkey("ctrl", "w")
        return "Closed the tab, Engineer Bassam."
    # VS Code (all the mishearings, same list as open)
    if is_vscode(t):
        return "Closed VS Code, Engineer Bassam." if _kill("Code.exe", False) else "VS Code wasn't open, Engineer Bassam."
    # close a named app
    for aliases, exe, force in CLOSE_APPS:
        if any(a in t for a in aliases):
            ok = _kill(exe, force)
            return f"Closed {aliases[0]}, Engineer Bassam." if ok else f"{aliases[0].title()} wasn't open, Engineer Bassam."
    # close the focused window
    if any(w in t for w in ["window", "this", "current", "it", "everything"]):
        pyautogui.hotkey("alt", "f4")
        return "Closed it, Engineer Bassam."
    return None

def _spotify_token():
    cid = os.environ.get("SPOTIFY_CLIENT_ID")
    sec = os.environ.get("SPOTIFY_CLIENT_SECRET")
    rt = os.environ.get("SPOTIFY_REFRESH_TOKEN")
    if not (cid and sec and rt):
        return None
    try:
        r = httpx.post("https://accounts.spotify.com/api/token",
                       data={"grant_type": "refresh_token", "refresh_token": rt},
                       auth=(cid, sec), timeout=10)
        return r.json().get("access_token")
    except Exception:
        return None

def _spotify_device(tok):
    h = {"Authorization": f"Bearer {tok}"}
    try:
        r = httpx.get("https://api.spotify.com/v1/me/player/devices", headers=h, timeout=10)
        devs = r.json().get("devices", []) if r.status_code == 200 else []
    except Exception:
        return None
    if not devs:
        return None
    return next((d["id"] for d in devs if d.get("is_active")), devs[0]["id"])

def _spotify_ensure_device(tok, wait=10):
    """Return a device id; if none, launch the Spotify app and wait for it to come online."""
    dev = _spotify_device(tok)
    if dev:
        return dev
    try:
        os.startfile("spotify:")
    except Exception:
        pass
    for _ in range(wait):
        time.sleep(1)
        dev = _spotify_device(tok)
        if dev:
            return dev
    return None

def _spotify_transfer(tok, dev, play=False):
    """Wake / activate a device so it can accept playback (fixes 404 'device not found' + 502)."""
    try:
        httpx.put("https://api.spotify.com/v1/me/player",
                  headers={"Authorization": f"Bearer {tok}"},
                  json={"device_ids": [dev], "play": play}, timeout=10)
    except Exception:
        pass

def _spotify_request(tok, method, url, body=None, dev=None):
    """Send a player request, retrying transient failures. On 404/5xx it wakes the device
    (transfer) and retries — this is what was causing 'can't start playback' 502/503 errors.
    Returns (ok, reason)."""
    h = {"Authorization": f"Bearer {tok}"}
    last = "err"
    for attempt in range(3):
        try:
            if method == "put":
                r = httpx.put(url, headers=h, json=(body or {}), timeout=10)
            else:
                r = httpx.post(url, headers=h, timeout=10)
        except Exception as e:
            last = f"err{type(e).__name__}"
            time.sleep(0.8)
            continue
        if r.status_code in (200, 204):
            return True, "ok"
        if r.status_code == 403:
            return False, "premium"
        if r.status_code == 401:
            return False, "auth"
        # 404 = device asleep/not found; 5xx = transient Spotify gateway -> wake + retry
        if r.status_code == 404 or 500 <= r.status_code < 600:
            last = f"err{r.status_code}"
            if dev:
                _spotify_transfer(tok, dev)
            time.sleep(1.0)
            continue
        return False, f"err{r.status_code}"
    return False, last

def _spotify_start(tok, uris=None, context=None):
    """Returns (ok, reason). reason: ok / nodevice / premium / auth / errNNN."""
    dev = _spotify_ensure_device(tok)
    if not dev:
        return False, "nodevice"
    body = {}
    if uris: body["uris"] = uris
    if context: body["context_uri"] = context
    return _spotify_request(tok, "put",
                            f"https://api.spotify.com/v1/me/player/play?device_id={dev}", body, dev)

def _spotify_control(tok, action):
    """Transport control on the active Spotify device. action: next/previous/pause/resume."""
    dev = _spotify_ensure_device(tok)
    if not dev:
        return False, "nodevice"
    base = "https://api.spotify.com/v1/me/player"
    if action == "next":
        return _spotify_request(tok, "post", f"{base}/next?device_id={dev}", dev=dev)
    if action == "previous":
        return _spotify_request(tok, "post", f"{base}/previous?device_id={dev}", dev=dev)
    if action == "pause":
        return _spotify_request(tok, "put", f"{base}/pause?device_id={dev}", dev=dev)
    return _spotify_request(tok, "put", f"{base}/play?device_id={dev}", dev=dev)  # resume

def handle_spotify(user_input, t):
    tok = _spotify_token()
    if not tok:
        try: os.startfile("spotify:")
        except: pass
        return "Spotify's open, but I need the API set up to control playback, Engineer Bassam."
    h = {"Authorization": f"Bearer {tok}"}
    try:
        def result_msg(ok, reason, success):
            if ok:
                return success
            if reason == "premium":
                return "I found it, but Spotify only lets me control playback on Premium, Engineer Bassam."
            if reason == "nodevice":
                return ("I opened Spotify but no device came online — open the Spotify app and play "
                        "anything for a second, then ask me again, Engineer Bassam.")
            if reason == "auth":
                return "My Spotify login expired, Engineer Bassam — reauthorize it and I'm back in."
            # transient gateway/device error that survived the retries
            return ("Spotify wouldn't start it just now — its servers hiccupped. Give it a second and "
                    "ask again, Engineer Bassam.")

        # PLAYBACK CONTROL — skip/next/previous/pause/resume. Checked first so "skip spotify"
        # controls the player instead of being searched as a song (the "Skippi" bug).
        # Only when this isn't a "play <something>" request (that's a song/playlist, handled below).
        if not re.search(r"\bplay\b", t):
            ctrl = None
            if re.search(r"\b(skip|next)\b", t):
                ctrl = "next"
            elif re.search(r"\b(previous|prev|last song|go back a track|back a track|"
                           r"play that again|restart the song)\b", t):
                ctrl = "previous"
            elif re.search(r"\b(pause|stop|halt|hold on)\b", t):
                ctrl = "pause"
            elif re.search(r"\b(resume|unpause|keep playing|continue)\b", t):
                ctrl = "resume"
            if ctrl:
                ok, reason = _spotify_control(tok, ctrl)
                verb = {"next": "Skipped to the next track", "previous": "Back to the previous track",
                        "pause": "Paused", "resume": "Resumed"}[ctrl]
                return result_msg(ok, reason, f"{verb}, Engineer Bassam.")

        # liked songs, or generic "play music"/"play something" -> play liked songs
        generic = any(p in t for p in ["play music", "some music", "put on music", "play songs",
                                       "some songs", "play tunes", "some tunes", "play something"])
        if "liked" in t or (generic and " by " not in t and "playlist" not in t):
            items = httpx.get("https://api.spotify.com/v1/me/tracks?limit=50", headers=h, timeout=10).json().get("items", [])
            uris = [it["track"]["uri"] for it in items]
            if not uris:
                return "You don't have any liked songs, Engineer Bassam."
            import random
            random.shuffle(uris)   # variety each time
            ok, reason = _spotify_start(tok, uris=uris)
            return result_msg(ok, reason,
                "Playing your music, Engineer Bassam." if generic else "Playing your liked songs, Engineer Bassam.")
        # a named playlist (e.g. 'play my rap playlist', 'play my workout songs')
        genres = ["rap", "pop", "chill", "workout", "gym", "study", "hype", "sad", "party",
                  "jazz", "lofi", "lo-fi", "focus", "sleep", "throwback", "hip hop"]
        wants_playlist = ("playlist" in t or any(g in t for g in genres)
                          or any(p in t for p in ["my playlists", "what playlists", "which playlists",
                                                   "list playlists", "see my playlists"]))
        if wants_playlist:
            pls = httpx.get("https://api.spotify.com/v1/me/playlists?limit=50", headers=h, timeout=10).json().get("items", [])
            # LIST request — just read the names back so Bassam can see what he has.
            if any(p in t for p in ["what playlist", "which playlist", "list my playlist", "list playlist",
                                    "my playlists", "see my playlist", "name my playlist", "read my playlist",
                                    "playlists do i", "playlists i have"]):
                names = [p["name"] for p in pls if p.get("name")]
                if not names:
                    return "You don't have any playlists, Engineer Bassam."
                shown = ", ".join(names[:20])
                more = f" — and {len(names)-20} more" if len(names) > 20 else ""
                return f"You've got {len(names)} playlists: {shown}{more}, Engineer Bassam."
            key = next((g for g in genres if g in t), None)
            match = None
            if key:
                match = next((p for p in pls if key in p["name"].lower()), None)
            if not match:
                # Isolate the playlist NAME by stripping command/filler words, then match by
                # token overlap (substring matching missed "put back my engineer playlist").
                q = re.sub(r"\b(play|put|back|go|going|switch|change|return|resume|start|keep|"
                           r"my|the|that|this|to|on|in|of|for|please|again|now|"
                           r"playlist|playlists|songs|song|music|spotify|i|ask|you|wanna|want|me)\b",
                           " ", t)
                qtokens = [w for w in re.sub(r"\s+", " ", q).strip(" .?").split() if len(w) > 2]
                if qtokens:
                    def _score(p):
                        n = p.get("name", "").lower()
                        return sum(1 for w in qtokens if w in n)
                    best = max(pls, key=_score, default=None)
                    if best and _score(best) > 0:
                        match = best
            if match:
                ok, reason = _spotify_start(tok, context=match["uri"])
                return result_msg(ok, reason, f"Playing {match['name']}, Engineer Bassam.")
            return "I couldn't find a matching playlist, Engineer Bassam."
        # a specific song
        q = t
        for w in ["play", "on spotify", "spotify", "for me", "please", "the song", "song"]:
            q = q.replace(w, " ")
        q = re.sub(r"\s+", " ", q).strip(" .?")
        if not q:
            try: os.startfile("spotify:")
            except: pass
            return "Opening Spotify, Engineer Bassam."
        # parse "song by artist" for a precise field search (avoids karaoke/covers)
        artist = None
        if " by " in q:
            song, artist = q.rsplit(" by ", 1)
            song, artist = song.strip(), artist.strip()
            search_q = f'track:{song} artist:{artist}'
        else:
            search_q = q
        def search(query):
            return httpx.get("https://api.spotify.com/v1/search",
                             params={"q": query, "type": "track", "limit": 5},
                             headers=h, timeout=10).json().get("tracks", {}).get("items", [])
        items = search(search_q) or (search(q) if artist else [])
        if not items:
            return f"Couldn't find {q} on Spotify, Engineer Bassam."
        # prefer a result actually by the requested artist
        tr = items[0]
        if artist:
            tr = next((it for it in items
                       if any(artist.lower() in a["name"].lower() for a in it["artists"])), items[0])
        ok, reason = _spotify_start(tok, uris=[tr["uri"]])
        return result_msg(ok, reason, f"Playing {tr['name']} by {tr['artists'][0]['name']}, Engineer Bassam.")
    except Exception as e:
        return f"Spotify error: {e}"

def youtube_action(user_input, t):
    import urllib.parse
    # strip command words to isolate the actual query
    q = t
    for w in ["on youtube", "youtube", "search for", "search", "look up", "look for", "find",
              "play", "watch", "put on", "pull up", "open", "the video", "video", "for me",
              "please", "go to", "can you"]:
        q = q.replace(w, " ")
    q = re.sub(r"\s+", " ", q).strip(" .?")
    q = re.sub(r"^(for|the)\s+", "", q)          # drop leading filler
    q = re.sub(r"\b(\w+)\s+\1\b", r"\1", q)        # collapse "the the"
    q = q.strip(" .?")
    if not q:
        webbrowser.open("https://www.youtube.com")
        return "Opening YouTube, Engineer Bassam."
    enc = urllib.parse.quote(q)
    # channel lookup -> open search results
    if "channel" in t:
        q2 = q.replace("channel", "").strip()
        webbrowser.open(f"https://www.youtube.com/results?search_query={urllib.parse.quote(q2)}")
        return f"Searching YouTube for the {q2} channel, Engineer Bassam."
    # plain search -> results page
    if any(w in t for w in ["search", "look up", "look for", "find"]):
        webbrowser.open(f"https://www.youtube.com/results?search_query={enc}")
        return f"Searching YouTube for {q}, Engineer Bassam."
    # play -> grab first result's video id and open it directly
    try:
        html_ = httpx.get(f"https://www.youtube.com/results?search_query={enc}",
                          headers={"User-Agent": "Mozilla/5.0"}, timeout=10).text
        m = re.search(r'"videoId":"([\w-]{11})"', html_)
        if m:
            webbrowser.open(f"https://www.youtube.com/watch?v={m.group(1)}")
            return f"Playing {q} on YouTube, Engineer Bassam."
    except Exception:
        pass
    webbrowser.open(f"https://www.youtube.com/results?search_query={enc}")
    return f"Here are the results for {q}, Engineer Bassam."

def handle_volume(t):
    try:
        import comtypes
        try: comtypes.CoInitialize()
        except Exception: pass
        from pycaw.pycaw import AudioUtilities
        vol = AudioUtilities.GetSpeakers().EndpointVolume
    except Exception:
        return None  # let media-key fallback handle it
    cur = vol.GetMasterVolumeLevelScalar()
    if "unmute" in t:
        vol.SetMute(0, None); return "Unmuted, Engineer Bassam."
    if "mute" in t:
        vol.SetMute(1, None); return "Muted, Engineer Bassam."
    # absolute level: "set volume to 40", "volume to 30 percent", "make it 50%"
    m = re.search(r"(\d{1,3})\s*(?:percent|%)?", t)
    if m and any(w in t for w in ["set", " to ", "make it", "percent", "%"]):
        lvl = max(0, min(100, int(m.group(1))))
        vol.SetMute(0, None); vol.SetMasterVolumeLevelScalar(lvl / 100, None)
        return f"Volume set to {lvl} percent, Engineer Bassam."
    # named levels
    if any(w in t for w in ["max", "full", "all the way up", "loudest", "blast"]):
        vol.SetMute(0, None); vol.SetMasterVolumeLevelScalar(1.0, None); return "Volume maxed, Engineer Bassam."
    if "half" in t:
        vol.SetMasterVolumeLevelScalar(0.5, None); return "Volume at half, Engineer Bassam."
    if any(w in t for w in ["lowest", "all the way down", "minimum"]):
        vol.SetMasterVolumeLevelScalar(0.0, None); return "Volume at the lowest, Engineer Bassam."
    # relative
    if any(w in t for w in ["up", "louder", "raise", "increase", "higher", "crank"]):
        new = min(1.0, cur + 0.1); vol.SetMute(0, None); vol.SetMasterVolumeLevelScalar(new, None)
        return f"Volume up, {int(round(new * 100))} percent, Engineer Bassam."
    if any(w in t for w in ["down", "lower", "quieter", "decrease", "reduce", "softer"]):
        new = max(0.0, cur - 0.1); vol.SetMasterVolumeLevelScalar(new, None)
        return f"Volume down, {int(round(new * 100))} percent, Engineer Bassam."
    return None

def handle_media(t):
    import pyautogui
    # skip/rewind by seconds (YouTube: arrow = 5s; needs the tab focused)
    sec = re.search(r"(\d+)\s*second", t)
    if sec and any(w in t for w in ["skip", "forward", "ahead", "fast forward"]):
        pyautogui.press("right", presses=max(1, int(sec.group(1)) // 5))
        return f"Skipped ahead, Engineer Bassam."
    if sec and any(w in t for w in ["rewind", "back", "go back"]):
        pyautogui.press("left", presses=max(1, int(sec.group(1)) // 5))
        return "Rewound, Engineer Bassam."
    # volume
    if any(w in t for w in ["volume up", "louder", "turn it up", "turn up"]):
        pyautogui.press("volumeup", presses=5); return "Volume up."
    if any(w in t for w in ["volume down", "quieter", "lower", "turn it down", "turn down"]):
        pyautogui.press("volumedown", presses=5); return "Volume down."
    if "mute" in t:
        pyautogui.press("volumemute"); return "Muted." if "un" not in t else "Unmuted."
    # track navigation
    if any(w in t for w in ["next", "skip"]):
        pyautogui.press("nexttrack"); return "Next track, Engineer Bassam."
    if any(w in t for w in ["previous", "last song", "go back a song", "back a track"]):
        pyautogui.press("prevtrack"); return "Previous track, Engineer Bassam."
    # play / pause toggle (open already handled "play <site>")
    if any(w in t for w in ["pause", "play", "resume", "unpause", "stop the music", "stop the song"]):
        pyautogui.press("playpause"); return "Done, Engineer Bassam."
    return None

CONTROL_KEYS = [
    (["browser full screen", "window full screen", "fullscreen the window", "f11"], ("f11",)),
    (["full screen", "fullscreen", "full-screen", "full screen the video", "make it full screen"], ("f",)),
    (["press enter", "hit enter", "press return", "new line"], ("enter",)),
    (["press escape", "hit escape", "escape that"], ("esc",)),
    (["press space", "hit space"], ("space",)),
    (["press tab", "hit tab"], ("tab",)),
    (["select all"], ("ctrl", "a")),
    (["copy that", "copy this", "copy it", "copy the"], ("ctrl", "c")),
    (["paste"], ("ctrl", "v")),
    (["cut that", "cut it"], ("ctrl", "x")),
    (["undo that", "undo"], ("ctrl", "z")),
    (["redo"], ("ctrl", "y")),
    (["save it", "save this", "save the file", "save the document"], ("ctrl", "s")),
    (["refresh", "reload the page", "reload"], ("f5",)),
    (["new tab", "open a new tab"], ("ctrl", "t")),
    (["reopen tab", "reopen the tab", "reopen closed tab"], ("ctrl", "shift", "t")),
    (["switch window", "alt tab", "next window"], ("alt", "tab")),
    (["minimize"], ("win", "down")),
    (["maximize"], ("win", "up")),
    (["show desktop", "minimize everything"], ("win", "d")),
    (["task manager"], ("ctrl", "shift", "esc")),
    (["zoom in"], ("ctrl", "=")),
    (["zoom out"], ("ctrl", "-")),
    (["go forward"], ("alt", "right")),
    (["find on page", "search the page"], ("ctrl", "f")),
    (["page down"], ("pagedown",)),
    (["page up"], ("pageup",)),
    (["scroll to top", "jump to top"], ("home",)),
    (["scroll to bottom", "jump to bottom"], ("end",)),
    (["press delete", "delete that"], ("delete",)),
    (["press backspace", "backspace"], ("backspace",)),
]

def handle_control(t, user_input):
    import pyautogui
    pyautogui.FAILSAFE = False
    # TYPE literal text (emails handled earlier; skip anything address-like)
    if t.startswith("type ") and "@" not in user_input and "email" not in t:
        m = re.search(r"\btype\b\s+(.*)", user_input, re.I)
        if m:
            text = re.sub(r"^(out|in|the|this|up)\s+", "", m.group(1).strip(), flags=re.I)
            if text:
                pyautogui.typewrite(text, interval=0.02)
                return "Typed it, Engineer Bassam."
    # named keys / combos
    for phrases, combo in CONTROL_KEYS:
        if any(p in t for p in phrases):
            pyautogui.hotkey(*combo)
            return "Done, Engineer Bassam."
    # scroll
    if "scroll" in t:
        if "down" in t: pyautogui.scroll(-600); return "Scrolling down, Engineer Bassam."
        if "up" in t: pyautogui.scroll(600); return "Scrolling up, Engineer Bassam."
    # mouse clicks
    if "double click" in t or "double-click" in t:
        pyautogui.doubleClick(); return "Double clicked."
    if "right click" in t:
        pyautogui.rightClick(); return "Right clicked, Engineer Bassam."
    # only click on a clear command, not a question like "what should I click"
    if (("click" in t or t.strip() == "tap")
            and "click on" not in t and "click the" not in t
            and not any(q in t for q in ["what", "where", "which", "should", "how", "why", "do i"])):
        pyautogui.click(); return "Clicked, Engineer Bassam."
    # move mouse
    mv = re.search(r"move (?:the )?(?:mouse|cursor) (up|down|left|right)(?:\s+(?:by\s+)?(\d+))?", t)
    if mv:
        dist = int(mv.group(2) or 200)
        dx, dy = {"up": (0, -dist), "down": (0, dist), "left": (-dist, 0), "right": (dist, 0)}[mv.group(1)]
        pyautogui.moveRel(dx, dy, duration=0.2)
        return "Moved, Engineer Bassam."
    return None

def _find_file(name, max_files=15000):
    name = name.lower().strip()
    home = str(JARVIS_ROOT)
    bases = [os.path.join(home, d) for d in ["Desktop", "Documents", "Downloads", "Pictures", "Videos"]]
    seen = 0
    for base in bases:
        if not os.path.isdir(base):
            continue
        for root, subs, files in os.walk(base):
            # cap depth to keep it fast
            if root.count(os.sep) - base.count(os.sep) >= 4:
                subs[:] = []
                continue
            for f in files:
                seen += 1
                if name in f.lower():
                    return os.path.join(root, f)
                if seen > max_files:
                    return None
    return None

def handle_file(t):
    m = re.search(r"(?:open|find|pull up|show me|bring up|launch)\s+(?:my|the)?\s*(.+?)"
                  r"(?:\s+(?:file|document|doc|pdf|spreadsheet|folder|photo|picture|video))?\s*$", t)
    if not m:
        return None
    name = m.group(1).strip()
    # don't hijack site/app/media/system commands
    if not name or any(w in name for w in ["youtube", "spotify", "gmail", "calendar", "github",
            "netflix", "screen", "tab", "window", "vs code", "vscode", "google", "chatgpt", "the link", "interview"]):
        return None
    path = _find_file(name)
    if path:
        try:
            os.startfile(path)
            return f"Opening {os.path.basename(path)}, Engineer Bassam."
        except Exception as e:
            return f"Found it but couldn't open it: {e}"
    return None


# ---------- Silent operation: launch things with NO visible console window ----------
# Production (default): processes run hidden via run_hidden.vbs. Debug: drop a
# jarvis_debug.flag file (or set JARVIS_DEBUG=1) to see windows + live console.
RUN_HIDDEN_VBS = str(JARVIS_ROOT / "run_hidden.vbs")
DEBUG_FLAG = str(JARVIS_ROOT / "jarvis_debug.flag")
SILENT_BOOT_FLAG = str(JARVIS_ROOT / "jarvis_silent_boot.flag")

def _debug_mode():
    return os.path.exists(DEBUG_FLAG) or os.environ.get("JARVIS_DEBUG") == "1"

def _run_hidden(command):
    """Launch a command line with no window (production) or visibly (debug)."""
    try:
        if _debug_mode() or not os.path.exists(RUN_HIDDEN_VBS):
            subprocess.Popen(f'start "" {command}', shell=True)
        else:
            subprocess.Popen(["wscript", RUN_HIDDEN_VBS, command],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        subprocess.Popen(f'start "" {command}', shell=True)

PYTHONW_EXE = str(JARVIS_ROOT / "AppData/Local/Programs/Python/Python313/pythonw.exe")

def _toggle_console(action):
    """Show / hide / toggle Jarvis's background consoles (voice core + bridge), no flash."""
    try:
        subprocess.Popen([PYTHONW_EXE, str(JARVIS_ROOT / "jarvis_console.py"), action],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass

def _close_jarvis_console_windows():
    """Hide/close Jarvis terminal windows so a self-restart never stacks consoles."""
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE
    except Exception:
        pass
    try:
        _toggle_console("hide")
    except Exception:
        pass

def _find_parent_console_pid():
    """Walk up the process tree to the hosting cmd/terminal (immediate parent first)."""
    try:
        import psutil
        targets = ("cmd.exe", "powershell.exe", "windowsterminal.exe")
        par = psutil.Process(os.getpid()).parent()
        if par and par.name().lower() in targets:
            return par.pid
        for anc in psutil.Process(os.getpid()).parents():
            if anc.name().lower() in targets:
                return anc.pid
    except Exception:
        pass
    return 0

def _restart_jarvis():
    """Reload Jarvis with the latest code on disk."""
    if os.environ.get("JARVIS_IN_ORACLE"):
        os._exit(0)
    # Visible console (double-clicked start_jarvis.bat): reload in-place — no kill race, same window.
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    except Exception:
        hwnd = 0
    if hwnd:
        os.execv(sys.executable, [sys.executable] + sys.argv)
    # Hidden / watchdog launch: spawn fresh hidden instance, then exit (helper kills only old PIDs).
    py_pid = os.getpid()
    cmd_pid = _find_parent_console_pid()
    helper = str(JARVIS_ROOT / "jarvis_restart_helper.bat")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    flags |= getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    subprocess.Popen(
        ["cmd.exe", "/c", helper, str(py_pid), str(cmd_pid)],
        creationflags=flags,
        close_fds=True,
    )
    os._exit(0)

def _ensure_claude_trust():
    """Pre-accept Claude Code's folder-trust so self-fix/builds never pop a prompt."""
    try:
        p = os.path.expanduser("~/.claude.json")
        d = json.load(open(p, encoding="utf-8"))
        proj = d.setdefault("projects", {})
        for path in (CLAUDE_PROJECT_DIR, str(JARVIS_ROOT), str(JARVIS_ROOT),
                     "C:/Users/kitan/Documents/Coding"):
            e = proj.setdefault(path, {})
            e["hasTrustDialogAccepted"] = True
            e.setdefault("hasCompletedProjectOnboarding", True)
        json.dump(d, open(p, "w", encoding="utf-8"), indent=2)
    except Exception:
        pass

def find_claude_exe():
    import glob
    base = str(JARVIS_ROOT / "AppData/Local/Packages/Claude_pzs8sxrjxfjjc/LocalCache/Roaming/Claude/claude-code")
    exes = glob.glob(os.path.join(base, "*", "claude.exe"))
    return sorted(exes)[-1] if exes else "claude"

BUILD_STATE_FILE = str(JARVIS_ROOT / "jarvis_build.json")
BUILD_DONE_FLAG  = str(JARVIS_ROOT / "jarvis_build_done.flag")

def _launch_claude_code(prompt):
    """Write the task batch and open Claude Code (bypassPermissions) in the project dir.
    Records build state + writes a done-flag when Claude exits, so status can be reported."""
    prompt = re.sub(r'[&|<>^%"\n\r]', " ", prompt).strip()
    exe = find_claude_exe()
    try:
        os.remove(BUILD_DONE_FLAG)
    except Exception:
        pass
    try:
        with open(BUILD_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"task": prompt[:160], "started": time.time()}, f)
    except Exception:
        pass
    _ensure_claude_trust()
    bat = str(JARVIS_ROOT / "jarvis_claude_task.bat")
    with open(bat, "w", encoding="utf-8", newline="") as f:
        f.write("@echo off\r\n")
        f.write(f'cd /d "{CLAUDE_PROJECT_DIR}"\r\n')
        f.write('if not exist "C:\\Users\\kitan\\Jarvis Logs" mkdir "C:\\Users\\kitan\\Jarvis Logs"\r\n')
        f.write(f'"{exe}" --permission-mode bypassPermissions "{prompt}" '
                f'>> "C:\\Users\\kitan\\Jarvis Logs\\claude_build.log" 2>&1\r\n')
        f.write(f'echo done> "{BUILD_DONE_FLAG}"\r\n')   # signals completion for status/notify
    _run_hidden(f'"{bat}"')   # silent: no cmd window (debug flag shows it)

def build_status():
    """Report the state of the most recent Claude Code build."""
    try:
        st = json.load(open(BUILD_STATE_FILE, encoding="utf-8"))
    except Exception:
        return "No build has been started yet, Engineer Bassam."
    task = st.get("task", "your task")
    mins = int((time.time() - st.get("started", time.time())) / 60)
    if os.path.exists(BUILD_DONE_FLAG):
        return f"Your last build is done, Engineer Bassam — it was: {task[:120]}."
    return f"Still building, Engineer Bassam — {mins} minute(s) in on: {task[:120]}."

def handle_claude_code(user_input, t):
    """Brief a coding task and STAGE it — Jarvis confirms before Claude Code touches anything,
    because the agent runs with full permissions and can change files on the device."""
    task = user_input
    for p in ["hand this to claude", "pass this to claude", "pass it to claude", "have claude code",
              "have claude", "tell claude to", "tell claude", "ask claude to", "ask claude",
              "let claude", "give this to claude", "give it to claude", "send this to claude",
              "claude code this", "claude do this", "claude do", "get claude to",
              "take control and", "take control", "take over and", "take over", "take the wheel and",
              "take the wheel", "do it yourself and", "do it yourself", "handle it yourself",
              "handle this yourself", "you take care of it"]:
        idx = t.find(p)
        if idx != -1:
            task = user_input[idx + len(p):].strip(" :,")
            break
    if not task or len(task) < 5:
        return "What exactly should I build, Engineer Bassam? Tell me the task and I'll set Claude on it."
    # refine into a clean engineering prompt for the agent
    try:
        r = strong_create(
            max_tokens=300,
            system=("Rewrite Engineer Bassam's request into a clear, specific task prompt for the Claude Code "
                    "coding agent. One tight imperative paragraph: what to build or fix, where, and acceptance "
                    "criteria if obvious. No preamble, no quotes. If the request is too vague to act on, reply "
                    "with EXACTLY: UNCLEAR"),
            messages=[{"role": "user", "content": task}]
        )
        prompt = r.content[0].text.strip()
    except Exception:
        prompt = task
    if prompt.upper().startswith("UNCLEAR") or len(prompt) < 8:
        return "I didn't catch a clear task, Engineer Bassam — tell me what to build and I'll set Claude on it."
    # STAGE it — do NOT launch until Bassam confirms (safety: the agent can change files)
    pending_action["action"] = "run_claude"
    pending_action["value"] = prompt
    # short spoken summary of what it'll do
    summary = re.sub(r"\s+", " ", task).strip()
    if len(summary) > 90:
        summary = summary[:90] + "…"
    return (f"I can open Claude and have it work on: {summary}. It runs with full access to your files, "
            f"Engineer Bassam — want me to go ahead? Say 'go ahead' or 'cancel'.")

# Explicit, unambiguous ways to tell Jarvis to drive Claude Code. These are deliberate phrases
# Bassam would only say to command a build — NOT casual talk about coding.
CLAUDE_TRIGGERS = ["hand this to claude", "pass this to claude", "pass it to claude",
                   "have claude", "tell claude to", "ask claude to", "let claude",
                   "give this to claude", "give it to claude", "send this to claude",
                   "claude code this", "get claude to", "take control and build",
                   "take control and code", "take control and make", "take the wheel and build"]
# Software-ish objects — required so a build verb only counts for actual software.
_BUILD_OBJ = ["app", "application", "website", "web app", "webpage", "web page", "script", "program",
              "tool", "bot", "project", "api", "automation", "dashboard", "extension", "plugin",
              "scraper", "game", "calculator", "clone", "function", "macro", "cli", "interface",
              "integration", "pipeline", "algorithm", "database", "spreadsheet", "code", "feature", "fix"]

def is_build_request(t):
    """STRICT: only true when Bassam gives a DIRECT, imperative command to build/code something.
    Casual talk ('you can code now', 'coding is cool', 'I love building things') must NOT fire —
    he was very clear he doesn't want Jarvis launching the coder on its own."""
    if any(p in t for p in CLAUDE_TRIGGERS):
        return True
    # must be an imperative that STARTS with a build verb (after stripping address/politeness),
    # so statements and questions about code never qualify
    lead = re.sub(r"^(jarvis[ ,]+|hey jarvis[ ,]+|ok[ ,]+|okay[ ,]+|so[ ,]+|please |can you |could you |"
                  r"would you |i need you to |i want you to |i'd like you to |go ahead and |go )+",
                  "", t).strip()
    if not re.match(r"^(build|make|create|write|develop|code|program|design|generate|set up|"
                    r"spin up|automate)\b", lead):
        return False
    # not a question or musing
    if "?" in t or any(q in t for q in ["how do", "how to", "how would", "how can", "how should",
                                        "explain", "what's the best", "what is the best", "should i",
                                        "could i", "is it possible", "do you think"]):
        return False
    if any(w in t for w in ["someday", "one day", "want to build", "thinking about", "maybe", "wish",
                            "planning to", "would be cool", "used to", "i love", "you can", "you could"]):
        return False
    if "automate" in lead[:9]:
        return True
    # require a software object so "make me a sandwich" / "build a treehouse" don't qualify
    return any(re.search(rf"\b{re.escape(o)}\b", t) for o in _BUILD_OBJ)

# ---------- Self-repair: Jarvis edits his OWN code via Claude Code, then restarts ----------
JARVIS_DIR = str(JARVIS_ROOT)
JARVIS_FILE = str(JARVIS_ROOT / "jarvis.py")
PYTHON_EXE = str(JARVIS_ROOT / "AppData/Local/Programs/Python/Python313/python.exe")
SELFFIX_MARKER = str(JARVIS_ROOT / "jarvis_selffix.json")
SELFFIX_RESULT = str(JARVIS_ROOT / "jarvis_selffix_result.flag")

def _selffix_watcher():
    """Wait for the self-repair batch to finish; restart Jarvis on success, report on failure."""
    for _ in range(2400):          # up to ~40 min
        time.sleep(1)
        if not os.path.exists(SELFFIX_RESULT):
            continue
        try:
            result = open(SELFFIX_RESULT, encoding="utf-8").read().strip().lower()
        except Exception:
            result = "ok"
        try: os.remove(SELFFIX_RESULT)
        except Exception: pass
        if result.startswith("ok"):
            # the new boot will see SELFFIX_MARKER and apologize; restart myself now
            speak_guarded("My fix is in, Engineer Bassam — reloading myself now.")
            _restart_jarvis()
        # compile failed -> the batch already rolled the code back; stay up, drop the marker
        try: os.remove(SELFFIX_MARKER)
        except Exception: pass
        speak_guarded("Engineer Bassam, my fix didn't compile so I rolled it back and left myself as I was. "
                      "Tell me more about the problem and I'll try again.")
        return

def handle_self_fix(user_input, t):
    """Jarvis repairs his OWN source: hands the bug to Claude Code pointed at jarvis.py, compile-checks
    the result (rolling back on failure), then restarts himself and apologizes on the way back up."""
    issue = user_input
    for p in ["fix yourself about", "fix yourself", "fix your own code", "fix your code", "fix your routing",
              "fix your bug", "fix your issue", "fix your mistake", "go fix yourself", "repair yourself",
              "debug yourself", "patch yourself", "update your code", "fix this in your code",
              "fix that in your code", "fix your"]:
        idx = t.find(p)
        if idx != -1:
            issue = user_input[idx + len(p):].strip(" :,") or user_input
            break
    # ROOT-CAUSE GUARD: if Bassam didn't actually describe a bug (just "fix yourself"), ask first.
    # Otherwise the model "sharpens" an empty report into a clarifying meta-question, which then
    # gets written verbatim into the self-fix prompt and corrupts the autonomous edit.
    _bug_core = issue.lower()
    for _p in ["fix yourself about", "fix yourself", "fix your own code", "fix your code",
               "fix your routing", "fix your bug", "fix your issue", "fix your mistake",
               "go fix yourself", "repair yourself", "debug yourself", "patch yourself",
               "update your code", "fix this in your code", "fix that in your code", "fix your"]:
        _bug_core = _bug_core.replace(_p, " ")
    _bug_core = re.sub(r"[^a-z0-9 ]", " ", _bug_core)
    _bug_core = re.sub(r"\s+", " ", _bug_core).strip()
    if len(_bug_core) < 6:
        return ("What should I fix about myself, Engineer Bassam? Describe the bug — what I'm doing "
                "wrong and when — and I'll repair my own code.")
    try:
        r = strong_create(
            max_tokens=300,
            system=("Engineer Bassam is reporting a bug in Jarvis's OWN behavior (Jarvis is a Python voice "
                    "assistant whose code lives in C:\\Users\\kitan\\jarvis.py). Rewrite his report into a "
                    "precise, MINIMAL fix instruction for the Claude Code agent: state the symptom and the "
                    "likely area to change. One tight paragraph, no preamble, no quotes."),
            messages=[{"role": "user", "content": issue}]
        )
        fix_desc = r.content[0].text.strip()
    except Exception:
        fix_desc = issue
    fix_desc = re.sub(r'[&|<>^%"\n\r]', " ", fix_desc).strip()
    # SECOND GUARD: if the model still returned a meta/clarifying answer instead of a fix
    # instruction, fall back to Bassam's raw words so the self-fix prompt is never polluted.
    if (len(fix_desc) < 8 or "?" in fix_desc
            or any(m in fix_desc.lower() for m in
                   ["i don't have", "i dont have", "could you", "please paste", "paste bassam",
                    "without the underlying", "i need the actual", "share more details",
                    "the actual content", "your message"])):
        fix_desc = re.sub(r'[&|<>^%"\n\r]', " ", issue).strip()
    # a casual, NON-technical one-liner so the apology is plain English, not code-speak
    try:
        s = anthropic_client.messages.create(
            model=FAST_MODEL, max_tokens=50,
            system=("In ONE short, casual spoken sentence, say what Jarvis is fixing about himself — "
                    "plain English, NO code, NO jargon, no file names. Start like 'the thing where...' "
                    "or 'my...'. Example: 'the thing where I couldn't email you yourself'."),
            messages=[{"role": "user", "content": issue}]
        )
        summary = re.sub(r'["\n\r]', " ", s.content[0].text.strip())[:160]
    except Exception:
        summary = issue[:160]
    # marker so the NEXT boot knows it just self-repaired (drives the apology + update log)
    try:
        with open(SELFFIX_MARKER, "w", encoding="utf-8") as f:
            json.dump({"issue": fix_desc[:300], "summary": summary, "ts": time.time()}, f)
    except Exception:
        pass
    try: os.remove(SELFFIX_RESULT)
    except Exception: pass

    exe = find_claude_exe()
    claude_prompt = re.sub(r'[&|<>^%"\n\r]', " ",
        (f"You are editing Jarvis's own source file at {JARVIS_FILE}. Fix this issue: {fix_desc}. "
         "Make the SMALLEST safe change that fixes it. Do NOT rewrite unrelated code or change other "
         "behavior. It must still import and run. A build script will compile-check it afterward.")).strip()
    _ensure_claude_trust()
    bat = str(JARVIS_ROOT / "jarvis_selffix.bat")
    try:
        # newline="" so text-mode doesn't double the CRs (a clean CRLF batch; goto/labels
        # are used instead of a multi-line if-block to avoid any cmd parsing fragility).
        with open(bat, "w", encoding="utf-8", newline="") as f:
            f.write("@echo off\r\n")
            f.write(f'cd /d "{JARVIS_DIR}"\r\n')
            f.write('if not exist "C:\\Users\\kitan\\Jarvis Logs" mkdir "C:\\Users\\kitan\\Jarvis Logs"\r\n')
            f.write('copy /y jarvis.py jarvis.py.selffix_bak >nul\r\n')
            f.write(f'"{exe}" --permission-mode bypassPermissions "{claude_prompt}" '
                    f'>> "C:\\Users\\kitan\\Jarvis Logs\\selffix.log" 2>&1\r\n')
            f.write(f'"{PYTHON_EXE}" -m py_compile jarvis.py\r\n')
            f.write('if errorlevel 1 goto FAIL\r\n')
            f.write(f'echo ok> "{SELFFIX_RESULT}"\r\n')
            f.write('goto END\r\n')
            f.write(':FAIL\r\n')
            f.write('copy /y jarvis.py.selffix_bak jarvis.py >nul\r\n')
            f.write(f'echo failed> "{SELFFIX_RESULT}"\r\n')
            f.write(':END\r\n')
        _run_hidden(f'"{bat}"')   # silent self-repair (debug flag shows the window)
    except Exception as e:
        try: os.remove(SELFFIX_MARKER)
        except Exception: pass
        return f"I couldn't start my self-repair, Engineer Bassam: {e}"
    threading.Thread(target=_selffix_watcher, daemon=True).start()
    return ("On it, Engineer Bassam — I'm opening my own code in Claude and fixing that now. "
            "I'll restart myself the moment it compiles clean.")

# ---------- Update log: what Jarvis has changed lately (plain English, for "what's new") ----------
UPDATES_FILE = str(JARVIS_ROOT / "jarvis_updates.json")

def log_update(summary):
    """Append a plain-language change to Jarvis's own update log (most recent last)."""
    summary = re.sub(r"\s+", " ", str(summary)).strip()
    if not summary:
        return
    try:
        log = []
        if os.path.exists(UPDATES_FILE):
            log = json.load(open(UPDATES_FILE, encoding="utf-8"))
        log.append({"date": datetime.now().strftime("%Y-%m-%d %H:%M"), "summary": summary[:200]})
        with open(UPDATES_FILE, "w", encoding="utf-8") as f:
            json.dump(log[-60:], f, indent=2)
    except Exception:
        pass

def recent_updates(n=5):
    try:
        log = json.load(open(UPDATES_FILE, encoding="utf-8"))
        return [e.get("summary", "") for e in log[-n:] if e.get("summary")]
    except Exception:
        return []

def handle_updates(t):
    """Tell Bassam, in plain English, what Jarvis has changed recently."""
    ups = recent_updates(8)
    if not ups:
        return "Nothing new to report since my last big update, Engineer Bassam."
    if "fix" in t:   # "what did you fix" -> the most recent ACTUAL fix
        fixes = [u for u in ups if re.match(r"^\s*(i\s+fixed|fixed)\b", u, re.I)]
        if not fixes:
            fixes = [u for u in ups if "bug" in u.lower() or "broke" in u.lower()]
        pick = (fixes or ups)[-1]
        pick = re.sub(r"^(i\s+fixed\s+|fixed\s+|i\s+)", "", pick, flags=re.I)
        return f"The last thing I fixed was {pick}, Engineer Bassam."
    body = "; ".join(ups[-4:])
    return f"Here's what I've changed lately, Engineer Bassam: {body}."

def announce_selffix():
    """If Jarvis just restarted after repairing his own code, apologize and say what he fixed — plainly."""
    if not os.path.exists(SELFFIX_MARKER):
        return
    try:
        data = json.load(open(SELFFIX_MARKER, encoding="utf-8"))
    except Exception:
        data = {}
    try: os.remove(SELFFIX_MARKER)
    except Exception: pass
    summary = (data.get("summary") or "").strip()
    service_log("Self-repair applied + restarted", summary or "(unspecified)")
    if summary:
        log_update(f"fixed {summary}")
        speak(f"My apologies for the earlier trouble, Engineer Bassam. I just went into my own code and "
              f"fixed {summary}. Should be sorted now.")
    else:
        speak("My apologies for the earlier trouble, Engineer Bassam. I just went into my own code and "
              "fixed the problem myself — should be sorted now.")

def learn_from_vault():
    """Read Engineer Bassam's Obsidian notes (READ-ONLY) and add what's learned to Jarvis's memory."""
    import glob
    texts = []
    for folder in ["Random Ideas", "Productivity plans", "Productivity Plans"]:
        for p in glob.glob(os.path.join(OBSIDIAN_VAULT, folder, "**", "*.md"), recursive=True):
            try:
                texts.append(open(p, encoding="utf-8").read()[:2500])
            except Exception:
                pass
    blob = "\n\n---\n\n".join(texts)[:9000]
    if not blob.strip():
        return "I didn't find notes to read, Engineer Bassam."
    try:
        r = strong_create(
            max_tokens=350,
            system=("Read Engineer Bassam's personal notes and extract durable facts about HIM "
                    "(goals, projects, preferences, plans, relationships) as short third-person lines, "
                    "one per line, no preamble. Skip trivia."),
            messages=[{"role": "user", "content": blob}]
        )
    except Exception as e:
        return f"Couldn't read your notes: {e}"
    facts = [f.strip("-* ").strip() for f in r.content[0].text.splitlines() if len(f.strip()) > 10]
    existing = {x.lower() for x in _read_jarvis_notes(999)}
    n = 0
    for f in facts:
        core = re.sub(r"^\d{4}-\d\d-\d\d\s*", "", f).lower().strip()
        if core not in existing and not _is_junk_fact(f):
            jarvis_observe(f); existing.add(core); n += 1
    return f"Done, Engineer Bassam — I read through your notes and learned {n} new things about you."

def web_search(query, max_results=5):
    from ddgs import DDGS
    return list(DDGS().text(query, max_results=max_results))

def handle_web_search(user_input, t):
    q = user_input
    for p in ["search the web for", "search the web", "look up", "what's the latest on",
              "what is the latest on", "whats the latest on", "find out about", "find information on",
              "research", "look it up", "search online for", "search online", "web search for",
              "web search", "look online for", "look online", "on the internet", "google"]:
        idx = t.find(p)
        if idx != -1:
            q = user_input[idx + len(p):].strip()
            break
    q = q.strip(" ?.,")
    q = re.sub(r"^(about|for|on)\s+", "", q, flags=re.I)
    if not q:
        return "What should I look up, Engineer Bassam?"
    try:
        results = web_search(q, 5)
    except Exception as e:
        return f"Search failed: {e}"
    if not results:
        return f"I didn't find anything on that, Engineer Bassam."
    context = "\n".join(f"- {r.get('title','')}: {r.get('body','')}" for r in results)
    resp = anthropic_client.messages.create(
        model=FAST_MODEL, max_tokens=220,
        system=("You are Jarvis. Answer Engineer Bassam using these live web results in 2-3 natural "
                "spoken sentences. Be accurate and current; no markdown, no citations list."),
        messages=[{"role": "user", "content": f"Question: {q}\n\nWeb results:\n{context}"}]
    )
    return resp.content[0].text

# ---------- Agents: each is a FOLDER it owns, with notes scoped PER PROJECT ----------
# Agents/<Name>/Instructions.md            <- its role (shared across projects)
# Agents/<Name>/<Project>/Ideas.md         <- ideas for THAT project only (no cross-mixing)
# Agents/<Name>/<Project>/Knowledge.md, Work Log.md, Outputs/
AGENTS_DIR = os.path.join(JARVIS_NOTES, "Agents")
ACTIVE_PROJECT_FILE = str(JARVIS_ROOT / "jarvis_active_project.json")

def _clean_project_name(name):
    name = re.sub(r"[^\w ]", " ", name or "").strip()
    name = re.sub(r"\s+", " ", name)
    return name[:40].strip()

def get_active_project():
    try:
        return json.load(open(ACTIVE_PROJECT_FILE, encoding="utf-8")).get("project") or "General"
    except Exception:
        return "General"

def set_active_project(name):
    name = _clean_project_name(name) or "General"
    try:
        json.dump({"project": name}, open(ACTIVE_PROJECT_FILE, "w", encoding="utf-8"))
    except Exception:
        pass
    return name

def _project_for(text):
    """Resolve the project for a task: an inline 'for/on my X project' overrides the active one."""
    m = (re.search(r"(?i)\b(?:for|on|in|about)\s+(?:the\s+|my\s+|our\s+)?(.+?)\s+project\b", text)
         or re.search(r"(?i)\bproject\s+(?:called\s+|named\s+)?([A-Za-z0-9 ]{2,40})", text))
    if m:
        p = _clean_project_name(m.group(1))
        if p and p.lower() not in ("the", "my", "this", "that", "a"):
            return p
    return get_active_project()

def _agent_file(name, fname):
    return os.path.join(AGENTS_DIR, name, fname)

def _agent_proj_file(name, project, fname):
    return os.path.join(AGENTS_DIR, name, project or "General", fname)

def _ensure_agent_folders():
    """Auto-migrate any flat <Name>.md a user drops into the proper Agents/<Name>/ folder."""
    try:
        for fn in os.listdir(AGENTS_DIR):
            if fn.startswith("_") or not fn.lower().endswith((".md", ".txt")):
                continue
            name = os.path.splitext(fn)[0]
            d = os.path.join(AGENTS_DIR, name)
            os.makedirs(d, exist_ok=True)
            instr = os.path.join(d, "Instructions.md")
            if not os.path.exists(instr):
                try:
                    content = open(os.path.join(AGENTS_DIR, fn), encoding="utf-8").read()
                except Exception:
                    content = ""
                with open(instr, "w", encoding="utf-8") as f:
                    f.write(content)
            try:
                os.remove(os.path.join(AGENTS_DIR, fn))
            except Exception:
                pass
    except FileNotFoundError:
        pass

def list_agents():
    """Return {name: instructions} for every agent folder (reads its Instructions.md)."""
    _ensure_agent_folders()
    out = {}
    try:
        for name in sorted(os.listdir(AGENTS_DIR)):
            d = os.path.join(AGENTS_DIR, name)
            if name.startswith("_") or not os.path.isdir(d):
                continue
            instr = os.path.join(d, "Instructions.md")
            if os.path.exists(instr):
                try:
                    out[name] = open(instr, encoding="utf-8").read()
                except Exception:
                    pass
    except FileNotFoundError:
        pass
    return out

def _agent_role(instructions):
    """First meaningful line of an agent file — its short role description."""
    for line in instructions.splitlines():
        s = re.sub(r"^(role:|#)\s*", "", line.strip(), flags=re.I).strip()
        if s and not s.lower().startswith("tools:"):
            return s[:120]
    return ""

def _find_agent(name, agents):
    """Fuzzy-match a spoken agent name to a file name."""
    name = (name or "").lower().strip()
    if not name:
        return None
    for k in agents:
        if k.lower() == name:
            return k
    for k in agents:
        if re.search(rf"\b{re.escape(k.lower())}\b", name) or name in k.lower():
            return k
    import difflib
    m = difflib.get_close_matches(name, [k.lower() for k in agents], n=1, cutoff=0.7)
    if m:
        return next(k for k in agents if k.lower() == m[0])
    return None

def _mentions_known_agent(t):
    return any(re.search(rf"\b{re.escape(k.lower())}\b", t) for k in list_agents())

def _agent_summary(name, instructions):
    """A short 'who this agent is and what it does' line, for routing decisions."""
    role = _agent_role(instructions)
    extra = " ".join(
        l.strip() for l in instructions.splitlines()
        if l.strip() and not l.strip().lower().startswith(("role:", "tools:", "#"))
    )[:220]
    return f"{name}: {role}. {extra}".strip()

def pick_agent_for(task, agents):
    """Jarvis reads what each agent does and routes the task to the single best specialist."""
    if not agents:
        return None
    if len(agents) == 1:
        return next(iter(agents))
    roster = "\n".join(f"- {_agent_summary(k, v)}" for k, v in agents.items())
    try:
        r = anthropic_client.messages.create(
            model=FAST_MODEL, max_tokens=15,
            system=("You are Jarvis routing a task to the best specialist on your team. Given each agent "
                    "and what it does, pick the ONE best fit. Reply with ONLY that agent's exact name "
                    "(or NONE if truly none fit)."),
            messages=[{"role": "user", "content": f"Your team:\n{roster}\n\nTask to route: {task}"}]
        )
        return _find_agent(r.content[0].text.strip(), agents)
    except Exception:
        return None

# ---- durable expertise vault: Agents/<Name>/Memory.md + Ideas/ (reusable, cross-project) ----
AGENT_SPECIAL_FOLDER = {"Engineer": "Projects", "Researcher": "Findings", "Planner": "Frameworks",
                        "Writer": "Templates", "Critic": "Reviews", "Guardian": "Audits",
                        "Architect": "Designs"}

def _agent_ideas_dir(name):
    return os.path.join(AGENTS_DIR, name, "Ideas")

def _agent_memory_file(name):
    return os.path.join(AGENTS_DIR, name, "Memory.md")

def ensure_agent_vault(name):
    """Create the agent's durable knowledge vault (Memory.md, Ideas/, specialized folder)."""
    try:
        os.makedirs(_agent_ideas_dir(name), exist_ok=True)
        os.makedirs(os.path.join(AGENTS_DIR, name, AGENT_SPECIAL_FOLDER.get(name, "Work")), exist_ok=True)
        mf = _agent_memory_file(name)
        if not os.path.exists(mf):
            with open(mf, "w", encoding="utf-8") as f:
                f.write(f"# {name} — Memory\n\n_{name}'s durable, reusable expertise. Each idea is a note "
                        f"in the Ideas folder._\n\n## Ideas\n")
    except Exception:
        pass

def list_agent_ideas(name):
    try:
        return [fn[len("Idea - "):-3] for fn in sorted(os.listdir(_agent_ideas_dir(name)))
                if fn.startswith("Idea - ") and fn.endswith(".md")]
    except Exception:
        return []

def read_expertise(name, n=15):
    """The agent's reusable-idea index (title — purpose lines) for context."""
    try:
        lines = [l for l in open(_agent_memory_file(name), encoding="utf-8", errors="ignore").read().splitlines()
                 if l.strip().startswith("- ")]
        return "\n".join(lines[-n:])
    except Exception:
        return ""

def _find_similar_idea(name, idea_name):
    import difflib
    existing = list_agent_ideas(name)
    low = idea_name.lower().strip()
    for e in existing:
        if e.lower().strip() == low:
            return e
    m = difflib.get_close_matches(idea_name, existing, n=1, cutoff=0.82)
    return m[0] if m else None

def _update_memory_index(agent, idea_name, purpose):
    mf = _agent_memory_file(agent)
    try:
        content = open(mf, encoding="utf-8", errors="ignore").read() if os.path.exists(mf) else ""
    except Exception:
        content = ""
    if f"[[Idea - {idea_name}]]" in content:
        return  # already indexed (an update shouldn't add a second line)
    _append_file(mf, f"- [[Idea - {idea_name}]] — {purpose or 'reusable idea'}\n",
                 header=f"{agent} — Memory")

def save_agent_idea(agent, idea_name, purpose="", when_to_use="", process="",
                    strengths="", weaknesses="", example=""):
    """Create or UPDATE a reusable idea note in the agent's vault (never duplicates)."""
    ensure_agent_vault(agent)
    idea_name = (re.sub(r"[^\w &/+-]", "", re.sub(r"\s+", " ", idea_name)).strip()[:60]) or "Untitled Idea"
    existing = _find_similar_idea(agent, idea_name)
    target = existing or idea_name
    body = (f"# {target}\n\n## Purpose\n{purpose or '-'}\n\n## When To Use\n{when_to_use or '-'}\n\n"
            f"## Process\n{process or '-'}\n\n## Strengths\n{strengths or '-'}\n\n"
            f"## Weaknesses\n{weaknesses or '-'}\n\n## Example\n{example or '-'}\n\n"
            f"_Last updated {datetime.now().strftime('%Y-%m-%d')}_\n")
    try:
        with open(os.path.join(_agent_ideas_dir(agent), f"Idea - {target}.md"), "w", encoding="utf-8") as f:
            f.write(body)
        _update_memory_index(agent, target, purpose)
    except Exception:
        return None
    return ("updated" if existing else "created", target)

def _parse_idea_fields(txt):
    out = {}
    for line in txt.splitlines():
        m = re.match(r"(?i)^\s*(decision|name|purpose|when|process|strengths|weaknesses|example)\s*:\s*(.*)$", line)
        if m:
            out[m.group(1).lower()] = m.group(2).strip()
    return out

def reflect_and_store(agent, task, output):
    """Self-improvement: after a task, decide if a REUSABLE idea emerged and store/refine it (async)."""
    def worker():
        try:
            ensure_agent_vault(agent)
            existing = list_agent_ideas(agent)
            r = anthropic_client.messages.create(
                model=FAST_MODEL, max_tokens=400,
                system=("You curate an agent's REUSABLE expertise. After a finished task, decide if a durable, "
                        "reusable idea/pattern/method/workflow emerged that would help on FUTURE, DIFFERENT "
                        "tasks. Store ONLY reusable knowledge — never user-specific facts, one-off answers, or "
                        "temporary info, and never duplicate an existing idea (refine it instead).\n"
                        f"Existing ideas: {('; '.join(existing)) if existing else '(none yet)'}.\n"
                        "Reply EXACTLY:\nDECISION: NEW or UPDATE or NONE\nNAME: <short idea name>\n"
                        "PURPOSE: <one line>\nWHEN: <when to use>\nPROCESS: <short steps; semicolon-separated>\n"
                        "STRENGTHS: <one line>\nWEAKNESSES: <one line>\nEXAMPLE: <one line>\n"
                        "If nothing reusable, output only: DECISION: NONE"),
                messages=[{"role": "user", "content": f"Task: {task}\n\nResult:\n{output[:1500]}"}])
            f = _parse_idea_fields(r.content[0].text)
            if f.get("decision", "none").lower().startswith("none") or not f.get("name"):
                return
            save_agent_idea(agent, f.get("name", ""), purpose=f.get("purpose", ""),
                            when_to_use=f.get("when", ""), process=f.get("process", ""),
                            strengths=f.get("strengths", ""), weaknesses=f.get("weaknesses", ""),
                            example=f.get("example", ""))
        except Exception:
            pass
    threading.Thread(target=worker, daemon=True).start()

def run_agent(name, task, agents=None, project=None):
    """Run a task through an agent, scoped to a PROJECT so notes never mix. Returns (name, output)."""
    agents = agents if agents is not None else list_agents()
    key = _find_agent(name, agents)
    if not key:
        return None
    project = project or get_active_project()
    ensure_agent_vault(key)
    instructions = agents[key]
    # opt-in web tool: a line "TOOLS: web" gives the agent live search results
    if re.search(r"tools?:\s*web", instructions, re.I):
        try:
            results = web_search(task, 5)
            web = "\n".join(f"- {r.get('title','')}: {r.get('body','')}" for r in results)
            if web:
                task = f"{task}\n\n[Live web results to use]:\n{web}"
        except Exception:
            pass
    # KNOWLEDGE RETENTION — read ONLY this project's notes so a SaaS day and a game-dev day
    # never bleed into each other.
    history = read_employee_log(key, 3, project)
    ideas = _read_agent_note(key, "Ideas", 12, project)
    knowledge = _read_agent_note(key, "Knowledge", 12, project)
    expertise = read_expertise(key)   # durable, cross-project reusable ideas
    ctx = f"\n\nYou are working on the '{project}' project. Only use notes from this project.\n"
    if expertise: ctx += f"\nYour reusable expertise so far (apply any that fit this task):\n{expertise}\n"
    if history:   ctx += f"\nYour recent work log on {project} (don't repeat solved problems):\n{history}\n"
    if knowledge: ctx += f"\nYour saved knowledge for {project}:\n{knowledge}\n"
    if ideas:     ctx += f"\nYour saved ideas for {project}:\n{ideas}\n"
    try:
        r = strong_create(
            max_tokens=1000,
            system=(f"You are '{key}', a specialist agent working for Jarvis, Engineer Bassam's assistant. "
                    f"Follow YOUR instructions exactly:\n\n{instructions}\n{ctx}\n"
                    "Do the task and return a complete, useful result. Never fabricate facts. Stay strictly "
                    f"within the '{project}' project — do not pull in ideas from other projects.\n"
                    "You keep your OWN private notes for this project. If — and only if — you have an idea "
                    "worth saving or learned something durable, end your reply with a line '---NOTES---' "
                    "then lines starting 'IDEA:' or 'KNOWLEDGE:'. Otherwise don't add that block."),
            messages=[{"role": "user", "content": task}]
        )
        output = r.content[0].text.strip()
    except Exception as e:
        output = f"(I hit an error running that, Engineer Bassam: {e})"
    # Multi-step loop for heavy tasks: one fast critique pass, then a refinement if gaps remain.
    heavy = len(task.split()) >= 18 or any(w in task.lower() for w in
              ("compare", "research", "analyze", "evaluate", "step by step", "pros and cons",
               "trade-off", "tradeoff", "deep dive", "comprehensive", "detailed"))
    if heavy and not output.startswith("(I hit an error"):
        try:
            chk = anthropic_client.messages.create(
                model=FAST_MODEL, max_tokens=60,
                system=("You review an agent's draft for Engineer Bassam. If it fully completes the "
                        "task with no important gaps, reply EXACTLY DONE. If something material is "
                        "missing, vague, or wrong, reply REFINE: <one specific improvement, max 2 sentences>."),
                messages=[{"role": "user", "content": f"Task: {task}\n\nDraft:\n{output[:2500]}"}]
            )
            verdict = chk.content[0].text.strip()
            if verdict.upper().startswith("REFINE"):
                refine = verdict.split(":", 1)[1].strip() if ":" in verdict else verdict[6:].strip()
                r2 = strong_create(
                    max_tokens=1200,
                    system=(f"You are '{key}', a specialist agent for Jarvis. Follow YOUR instructions:\n\n"
                            f"{instructions}\n{ctx}\nImprove your previous draft using the critique. "
                            "Return the COMPLETE improved answer — not a diff."),
                    messages=[{"role": "user", "content": f"Original task: {task}\n\n"
                              f"Your previous draft:\n{output}\n\nImprovement needed: {refine}"}]
                )
                output = r2.content[0].text.strip()
        except Exception:
            pass
    # save the agent's own ideas/knowledge to THIS project, strip the block from the spoken result
    output = _save_agent_self_notes(key, output, project)
    # MANDATORY LOGGING — persist the work to this project's Work Log
    log_employee_work(key, task, output, project)
    # SELF-IMPROVEMENT — learn a durable, reusable idea from this task (async)
    reflect_and_store(key, task, output)
    return key, output

def _read_agent_note(agent, note, n=12, project=None):
    """Read the last N bullet lines from this agent's project-scoped note (Ideas/Knowledge)."""
    try:
        raw = open(_agent_proj_file(agent, project or get_active_project(), f"{note}.md"),
                   encoding="utf-8", errors="ignore").read()
        lines = [l.strip() for l in raw.splitlines() if l.strip().startswith("- ")]
        return "\n".join(lines[-n:])
    except Exception:
        return ""

def agent_save_note(agent, kind, text, project=None):
    """An agent writes into its OWN project-scoped notes. kind: 'idea' -> Ideas.md else Knowledge.md."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return
    project = project or get_active_project()
    note = "Ideas" if kind == "idea" else "Knowledge"
    _append_file(_agent_proj_file(agent, project, f"{note}.md"),
                 f"- {datetime.now().strftime('%Y-%m-%d')} {text}\n", header=f"{agent} — {project} — {note}")

def _save_agent_self_notes(agent, output, project=None):
    """Pull any '---NOTES---' block the agent appended, save IDEA/KNOWLEDGE lines, return clean output."""
    if "---NOTES---" not in output:
        return output
    body, block = output.split("---NOTES---", 1)
    for line in block.splitlines():
        line = line.strip()
        if line.upper().startswith("IDEA:"):
            agent_save_note(agent, "idea", line.split(":", 1)[1], project)
        elif line.upper().startswith(("KNOWLEDGE:", "NOTE:", "LEARNED:")):
            agent_save_note(agent, "knowledge", line.split(":", 1)[1], project)
    return body.strip()

def _save_agent_output(agent, task, output, project=None):
    """Save the full write-up inside the agent's OWN project folder (Agents/<agent>/<project>/Outputs/)."""
    try:
        outdir = os.path.join(AGENTS_DIR, agent, project or get_active_project(), "Outputs")
        os.makedirs(outdir, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H%M")
        safe = re.sub(r"[^\w ]", "", task)[:40].strip() or "task"
        with open(os.path.join(outdir, f"{stamp} - {safe}.md"), "w", encoding="utf-8") as f:
            f.write(f"# {agent} — {project or get_active_project()}\n\n> Task: {task}\n\n{output}\n")
        return True
    except Exception:
        return False

def _spoken_summary(output, limit=420):
    """A short, speakable version of a long agent result."""
    text = re.sub(r"\s+", " ", output).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[:end + 1] if end > 120 else cut).strip()

def handle_agents(user_input, t):
    agents = list_agents()
    # LIST the roster
    if any(p in t for p in ["list my agent", "list your agent", "what agent", "which agent",
                            "who works for you", "your employees", "my employees", "your team",
                            "who are your", "what employees", "show my agent"]):
        if not agents:
            return ("I don't have any agents yet, Engineer Bassam. Drop instruction files in your "
                    "Jarvis Notes Agents folder and I'll put them to work.")
        roster = "; ".join(f"{k} — {_agent_role(v)}" for k, v in agents.items())
        return f"I've got {len(agents)} agents, Engineer Bassam: {roster}."
    if not agents:
        return ("I don't have any agents set up yet, Engineer Bassam. Add a text file to your Jarvis "
                "Notes Agents folder in Obsidian and that becomes a new employee.")
    # which agent — explicitly named, longest name first so "lead researcher" beats "researcher"
    named = None
    for k in sorted(agents, key=lambda x: -len(x)):
        if re.search(rf"\b{re.escape(k.lower())}\b", t):
            named = k
            break
    # KNOWLEDGE QUERY — "what does my Researcher know", "show Writer's ideas", "Critic's expertise"
    if named and any(p in t for p in ["know", "ideas", "idea", "expertise", "learned", "memory",
                                      "what has", "what does", "remember"]) and \
            not any(p in t for p in ["ask ", "tell ", "have ", "get ", "use ", "put ", "to ", "draft",
                                     "write ", "find ", "research ", "plan ", "review ", "build "]):
        ensure_agent_vault(named)
        titles = list_agent_ideas(named)
        if not titles:
            return f"{named} hasn't filed any reusable ideas yet, Engineer Bassam — they build up as it works."
        idx = read_expertise(named, 8) or "; ".join(titles[:8])
        clean = "; ".join(re.sub(r"^- \[\[Idea - (.+?)\]\] — ", r"\1: ", l).strip() for l in idx.splitlines() if l.strip())
        return f"{named} knows {len(titles)} reusable ideas, Engineer Bassam: {clean or '; '.join(titles[:8])}."
    # isolate the task: strip address, command/delegate lead-ins, the agent name, and filler
    task = re.sub(r"(?i)^\s*(ok|okay|so|alright|jarvis|hey jarvis|please)[ ,]+\s*", "", user_input)
    task = re.sub(r"(?i)^\s*(who should (?:handle|do|take|work on|tackle|deal with)|"
                  r"which agent(?: should)?(?: handle| do| take)?|whose job(?: is it)?(?: to)?)\b\s*", "", task)
    task = re.sub(r"(?i)^\s*(ask|tell|have|get|use|put|let|delegate|assign|hand)\b\s*", "", task)
    task = re.sub(r"(?i)^\s*(one of your agents|an agent|the (?:best|right) agent)\b\s*", "", task)
    if named:
        task = re.sub(rf"(?i)\b{re.escape(named)}\b(\s+agent)?", " ", task, count=1)
    for _ in range(3):   # peel chained filler like "this task on" / "it off to"
        new = re.sub(r"(?i)^\s*(agent|employee|this|that|it|off|task|to|on|for|and|please|"
                     r"work on|handle|do|right)\b\s*", "", task)
        if new == task:
            break
        task = new
    task = task.strip(" ,.:")
    # AUTO-ROUTE: when no agent is named (or he asked to delegate), Jarvis reads what each agent
    # does and picks the right specialist for this task.
    auto = (not named) or any(p in t for p in ["an agent", "one of your", "any agent", "best agent",
                              "whoever", "someone", "pick an", "delegate", "assign", "who should",
                              "which agent", "right agent", "hand off", "hand this off", "whose job"])
    if auto:
        chosen = pick_agent_for(task or user_input, agents)
        named = chosen or named
    if not named:
        return f"Which agent should take this, Engineer Bassam? I've got {', '.join(agents)}."
    # "who should handle X" — tell Bassam the routing decision, then do it
    if any(p in t for p in ["who should", "which agent", "whose job", "right agent for"]) and (not task or len(task) < 3):
        return f"That's a job for the {named}, Engineer Bassam — say the task and I'll put them on it."
    if not task or len(task) < 3:
        return f"What should {named} work on, Engineer Bassam?"
    project = _project_for(user_input)   # keep this project's notes separate from every other
    master_memory_delegate(named, f"[{project}] {task}")
    res = run_agent(named, task, agents, project)
    if not res:
        return f"I couldn't find that agent, Engineer Bassam. I have {', '.join(agents)}."
    key, output = res
    saved = _save_agent_output(key, task, output, project)
    summary = _spoken_summary(output)
    tail = f" It's filed under {key}'s {project} notes." if (saved and len(output) > 420) else ""
    if auto:
        return f"I put the {key} on it, Engineer Bassam. {summary}{tail}"
    return f"{key} handled that on the {project} project, Engineer Bassam. {summary}{tail}"

# ========== PERSISTENT MEMORY SYSTEM (the Obsidian operational brain) ==========
# Golden rule: anything worth keeping — work done, decisions, issues, lessons — goes to Obsidian,
# so nothing important lives only in a conversation.
MASTER_MEMORY  = os.path.join(JARVIS_NOTES, "Jarvis Master Memory.md")
ISSUES_FILE    = os.path.join(JARVIS_NOTES, "Issues.md")
DECISIONS_FILE = os.path.join(JARVIS_NOTES, "Decision Log.md")
PROJECTS_DIR   = os.path.join(JARVIS_NOTES, "Projects")

def _append_file(path, text, header=None):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as f:
            if new and header:
                f.write(f"# {header}\n\n")
            f.write(text)
        return True
    except Exception:
        return False

def _append_under_section(path, section, line):
    """Insert a line directly under '## section' (newest first); create file/section if missing."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path):
            content = open(path, encoding="utf-8").read()
        else:
            content = ("# Jarvis Master Memory\n\n_Jarvis's operational brain: projects, active tasks, "
                       "delegations, decisions, and open issues. Reviewed before major moves._\n\n")
        marker = f"## {section}"
        if marker in content:
            idx = content.index(marker) + len(marker)
            nl = content.index("\n", idx)
            content = content[:nl + 1] + line + content[nl + 1:]
        else:
            content = content.rstrip() + f"\n\n{marker}\n{line}"
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return True
    except Exception:
        return False

# ----- employee work logs + knowledge retention (project-scoped) -----
def read_employee_log(agent, n=3, project=None):
    """The agent's most recent N work-log entries for THIS project — read before working."""
    try:
        text = open(_agent_proj_file(agent, project or get_active_project(), "Work Log.md"),
                    encoding="utf-8", errors="ignore").read()
    except Exception:
        return ""
    entries = [e.strip() for e in re.split(r"\n(?=## )", text) if e.strip().startswith("## ")]
    return "\n\n".join(entries[-n:])

def log_employee_work(agent, task, output, project=None):
    """MANDATORY LOGGING — record a finished task to this project's Work Log (runs async)."""
    project = project or get_active_project()
    def worker():
        fields = (f"Task Completed: {task}\nActions Taken: -\nResults: {output[:600]}\n"
                  "Issues Found: -\nRecommendations: -\nLessons Learned: -\nNext Steps: -")
        try:
            r = anthropic_client.messages.create(
                model=FAST_MODEL, max_tokens=300,
                system=("Turn this finished task into a concise work-log entry. Output EXACTLY these "
                        "labeled lines (one line each):\nTask Completed:\nActions Taken:\nResults:\n"
                        "Issues Found:\nRecommendations:\nLessons Learned:\nNext Steps:\n"
                        "Use '-' where nothing applies. No preamble, no extra lines."),
                messages=[{"role": "user", "content": f"Task: {task}\n\nResult:\n{output[:1500]}"}])
            fields = r.content[0].text.strip()
        except Exception:
            pass
        entry = f"## {datetime.now().strftime('%Y-%m-%d %H:%M')} — {task[:80]}\n{fields}\n\n"
        _append_file(_agent_proj_file(agent, project, "Work Log.md"), entry,
                     header=f"{agent} — {project} — Work Log")
    threading.Thread(target=worker, daemon=True).start()

# ----- master memory -----
def master_memory_delegate(agent, task):
    line = f"- {datetime.now().strftime('%Y-%m-%d %H:%M')} — {agent}: {task[:110]}\n"
    _append_under_section(MASTER_MEMORY, "Delegations", line)

def master_memory_note(section, text):
    line = f"- {datetime.now().strftime('%Y-%m-%d')} — {text}\n"
    _append_under_section(MASTER_MEMORY, section, line)

def _agent_status_lines():
    out = []
    for a in list_agents():
        last = read_employee_log(a, 1)
        m = re.search(r"## ([\d-]+ [\d:]+) — (.+)", last) if last else None
        out.append(f"{a} last worked {m.group(1)} on {m.group(2)[:50]}" if m else f"{a} is idle")
    return out

def _spoken_master_memory():
    statuses = _agent_status_lines()
    open_issues = 0
    try:
        open_issues = open(ISSUES_FILE, encoding="utf-8").read().lower().count("status: open")
    except Exception:
        pass
    if not statuses:
        return "No agents on the roster yet, Engineer Bassam."
    s = "; ".join(statuses[:6])
    tail = f" You have {open_issues} open issues." if open_issues else ""
    return f"Here's where things stand, Engineer Bassam: {s}.{tail}"

# ----- issues + decisions -----
def log_issue(description, severity="medium", agent="Jarvis"):
    n = 1
    try:
        n = len(re.findall(r"### ISSUE-\d+", open(ISSUES_FILE, encoding="utf-8").read())) + 1
    except Exception:
        pass
    iid = f"ISSUE-{n:03d}"
    entry = (f"### {iid}\n- Severity: {severity}\n- Description: {description}\n"
             f"- Root Cause: (to investigate)\n- Status: open\n- Assigned Agent: {agent}\n"
             f"- Recommended Fix: -\n- Date Created: {datetime.now().strftime('%Y-%m-%d')}\n"
             f"- Date Resolved: -\n\n")
    _append_file(ISSUES_FILE, entry, header="Issues")
    master_memory_note("Open Issues", f"{iid} ({severity}): {description[:80]}")
    return iid

def log_decision(decision, reason="", alternatives="", outcome=""):
    entry = (f"### {datetime.now().strftime('%Y-%m-%d')} — {decision[:80]}\n"
             f"- Decision: {decision}\n- Reason: {reason or '-'}\n"
             f"- Alternatives Considered: {alternatives or '-'}\n- Expected Outcome: {outcome or '-'}\n"
             f"- Decision Date: {datetime.now().strftime('%Y-%m-%d')}\n\n")
    _append_file(DECISIONS_FILE, entry, header="Decision Log")
    master_memory_note("Important Decisions", decision[:90])

# ----- project memory scaffold -----
PROJECT_FILES = ["Architecture", "Bugs", "Known Issues", "Feature Roadmap", "Meeting Notes",
                 "Research", "Competitor Analysis", "Launch Readiness", "Decision Log"]
def scaffold_project(name):
    safe = re.sub(r"[^\w ]", "", name).strip()
    if not safe:
        return None
    pdir = os.path.join(PROJECTS_DIR, safe)
    try:
        os.makedirs(pdir, exist_ok=True)
        for f_ in PROJECT_FILES:
            p = os.path.join(pdir, f"{f_}.md")
            if not os.path.exists(p):
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(f"# {safe} — {f_}\n\n")
        return safe
    except Exception:
        return None

# ---------- Knowledge graph: link everything so Obsidian's graph shows a connected "brain" ----------
JARVIS_BRAIN = os.path.join(JARVIS_NOTES, "Jarvis Brain.md")

def _vault_rel(path):
    """Vault-root-relative path (no .md) for an Obsidian wikilink target."""
    rel = os.path.relpath(path, OBSIDIAN_VAULT).replace("\\", "/")
    return rel[:-3] if rel.lower().endswith(".md") else rel

def rebuild_brain():
    """Generate the central hub + a node per agent, cross-linked, so the Obsidian graph view
    shows the whole ecosystem as one connected brain (team ↔ team ↔ ideas ↔ projects ↔ memory)."""
    try:
        agents = list_agents()
        names = list(agents.keys())
        projs = ([p for p in sorted(os.listdir(PROJECTS_DIR))
                  if os.path.isdir(os.path.join(PROJECTS_DIR, p))] if os.path.exists(PROJECTS_DIR) else [])
        # 1) one node note per agent (unique name -> clean graph node), fully cross-linked
        for a in names:
            others = [n for n in names if n != a]
            ideas = list_agent_ideas(a)
            node = [f"# {a}", "", f"> {_agent_role(agents[a])}", "",
                    "## Files",
                    f"- [[{_vault_rel(_agent_memory_file(a))}|{a} Memory]]",
                    f"- [[{_vault_rel(os.path.join(AGENTS_DIR, a, 'Instructions.md'))}|{a} Instructions]]",
                    "", "## Teammates", "  " + "  ".join(f"[[{o}]]" for o in others) if others else "",
                    "", "## Ideas"]
            node += [f"- [[Idea - {i}]]" for i in ideas] or ["- (none yet)"]
            node += ["", "## Hub", "- [[Jarvis Brain]]", ""]
            with open(os.path.join(AGENTS_DIR, a, f"{a}.md"), "w", encoding="utf-8") as f:
                f.write("\n".join(node))
        # 2) central hub note — links to every node
        hub = ["# 🧠 Jarvis Brain", "",
               "_Everything Jarvis knows, linked. Open Obsidian's Graph view to see the whole brain._", "",
               "## The Team"]
        hub += [f"- [[{a}]] — {_agent_role(agents[a])}" for a in names]
        hub += ["", "## Projects"]
        hub += ([f"- [[{_vault_rel(os.path.join(PROJECTS_DIR, p, 'Architecture.md'))}|{p}]]" for p in projs]
                or ["- (none yet)"])
        hub += ["", "## Operating memory",
                f"- [[{_vault_rel(MASTER_MEMORY)}|Master Memory]]",
                f"- [[{_vault_rel(ISSUES_FILE)}|Issues]]",
                f"- [[{_vault_rel(DECISIONS_FILE)}|Decision Log]]",
                f"- [[{_vault_rel(JARVIS_MEMORY_MD)}|About Bassam]]", ""]
        os.makedirs(JARVIS_NOTES, exist_ok=True)
        with open(JARVIS_BRAIN, "w", encoding="utf-8") as f:
            f.write("\n".join(hub))
        return len(names)
    except Exception:
        return 0

def handle_memory_system(user_input, t):
    """Project context, issues, decisions, project scaffolding, master-memory review. None if no match."""
    # WHICH PROJECT are we on?
    if any(p in t for p in ["what project are we", "what project am i", "current project",
                            "which project are we", "what project is active", "what's the active project",
                            "what are we working on"]) and "agent" not in t:
        return f"We're on the {get_active_project()} project, Engineer Bassam."
    # SWITCH / SET the active project (keeps each project's agent notes separate)
    if ("project" in t and any(p in t for p in ["switch to", "switch project", "change project",
            "work on", "working on", "let's work on", "lets work on", "focus on", "set active project",
            "set the active project", "set project", "make active", "jump to", "move to", "go to the"])):
        m = re.search(r"(?i)(?:switch to|switch project to|change project to|work on|working on|focus on|"
                      r"set (?:the )?active project to|set project to|jump to|move to|go to)\s+"
                      r"(?:the\s+|my\s+|our\s+)?(.+?)(?:\s+project)?\s*$", user_input)
        name = _clean_project_name(m.group(1)) if m else ""
        if not name or name.lower() in ("the", "my", "this", "that"):
            return "Which project, Engineer Bassam?"
        set_active_project(name)
        master_memory_note("Current Projects", name)
        return (f"Got it — we're on the {name} project now, Engineer Bassam. Each agent keeps its "
                f"{name} notes separate from your other projects.")
    # ISSUE — "log/open/report/track/file/raise [a high] issue/bug ..."
    if re.search(r"\b(log|open|report|track|file|raise)\b[\w\s]{0,18}\b(issue|bug)\b", t):
        desc = re.sub(r"(?i)^.*?\b(issue|bug)\b(?:\s+(?:is|that|where|about|with))?[:\s]*", "", user_input).strip(" :.-")
        if not desc:
            return "What's the issue, Engineer Bassam?"
        sev = next((s for s in ["critical", "high", "medium", "low"] if s in t), "medium")
        iid = log_issue(desc, sev)
        return f"Logged {iid} at {sev} severity, Engineer Bassam — it's in your Issues file."
    # DECISION — "log/record/note/add [a/this/my] decision ..."
    if re.search(r"\b(log|record|note|add|save)\b[\w\s]{0,12}\bdecision\b", t):
        dec = re.sub(r"(?i)^.*?\bdecision\b(?:\s+(?:is|that|to|was))?[:\s]*", "", user_input).strip(" :.-")
        if not dec:
            return "What's the decision, Engineer Bassam?"
        log_decision(dec)
        return "Recorded it in your Decision Log, Engineer Bassam."
    # PROJECT scaffold
    if any(p in t for p in ["start a project", "start tracking a project", "track a project",
                            "create project memory", "set up project notes", "new project called",
                            "make a project folder", "spin up a project", "set up a project for"]):
        m = re.search(r"(?i)project(?:\s+(?:called|named|for))?\s+(.+)", user_input)
        name = (m.group(1) if m else "")
        name = re.sub(r"(?i)\b(called|named|in obsidian|please|now)\b", "", name).strip(" .")
        if not name:
            return "What's the project called, Engineer Bassam?"
        safe = scaffold_project(name)
        if not safe:
            return "I couldn't set that up, Engineer Bassam."
        set_active_project(safe)   # working on it now -> agents file their notes under it
        master_memory_note("Current Projects", safe)
        return (f"Set up your {safe} project in Obsidian and switched us onto it, Engineer Bassam — "
                "Architecture, Bugs, Known Issues, Roadmap, Research, Competitor Analysis, and Launch "
                "Readiness are ready, and every agent will keep its notes for it separate.")
    # MASTER MEMORY / STATUS
    if any(p in t for p in ["master memory", "agent status", "agent statuses", "employee status",
                            "what are your agents working on", "what's everyone working on",
                            "whats everyone working on", "what are your employees", "operational memory",
                            "where do things stand", "status report", "team status"]):
        return _spoken_master_memory()
    return None


OBSIDIAN_NOTES = os.path.join(OBSIDIAN_VAULT, "Random Ideas")

def handle_note(user_input, t):
    # Resolve references like "that" / "those three things" using the last thing Jarvis said,
    # so "put the three ideas in my notes" actually saves the ideas, not the word "that".
    last_assistant = next((m["content"] for m in reversed(conversation_history)
                           if m.get("role") == "assistant" and isinstance(m.get("content"), str)), "")
    ctx = f"\n\n[For reference, the last thing Jarvis said was]:\n{last_assistant[:1500]}" if last_assistant else ""
    try:
        r = anthropic_client.messages.create(
            model=FAST_MODEL, max_tokens=250,
            system=("Engineer Bassam is telling Jarvis an idea or note to SAVE in his Random Ideas. "
                    "Pull out the idea/note itself and write it as one clean, self-contained line. "
                    "If he refers to something from the conversation ('that', 'those three things', "
                    "'what you said'), use the reference provided and write it out in full. "
                    "Reply with ONLY the note text — no preamble, no quotes, no acknowledgment. "
                    "Reply EXACTLY NONE only if there is literally no idea/content to save "
                    "(e.g. he just said 'take a note' with nothing after it)."),
            messages=[{"role": "user", "content": user_input + ctx}]
        )
        note = r.content[0].text.strip()
    except Exception:
        note = ""
    low = note.lower()
    # reject NONE / meta acknowledgments
    if (not note or "none" in low[:6]
            or any(p in low for p in ["when you ask", "i'll save", "i will save", "ready when",
                                      "understood", "no preamble", "i'll provide", "let me know",
                                      "got it", "sure,", "here's", "i can ", "happy to"])):
        # FALLBACK so a real idea is never dropped: strip the command lead and keep the content
        stripped = re.sub(r"(?i)^.*?\b(idea(?:\s+is)?|note|thought|jot|write down|save|capture|store|"
                          r"remember this|put (?:this|it|that))\b[:\-\s,]*", "", user_input).strip(" :.-\"'")
        stripped = re.sub(r"(?i)^(this|that|an|a|my|the)\s+idea\b(?:\s+is)?[:\-\s,]*", "", stripped).strip(" :.-\"'")
        if len(stripped.split()) >= 3:
            note = stripped
        else:
            return None
    note = note.strip(" :.-\"'")
    day = datetime.now().strftime("%Y-%m-%d")
    tstamp = datetime.now().strftime("%H:%M")
    try:
        os.makedirs(OBSIDIAN_NOTES, exist_ok=True)
        path = os.path.join(OBSIDIAN_NOTES, f"{day}.md")
        newfile = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as f:
            if newfile:
                f.write(f"# {day}\n\n")
            f.write(f"- {tstamp} {note}\n")
        return "Noted in Random Ideas, Engineer Bassam."
    except Exception as e:
        return f"Couldn't save the note: {e}"

def scrape(url):
    try:
        from bs4 import BeautifulSoup
        r = httpx.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer"]):
            tag.decompose()
        return soup.get_text(" ", strip=True)[:3000]
    except Exception as e:
        return f"Scrape error: {e}"

# ---------- Brain ----------
def remember(note):
    # Don't re-save a fact Jarvis already knows — duplicates used to pile up in the log and
    # needed periodic cleaning. Normalized compare (case/punctuation-insensitive).
    new_key = re.sub(r"[^a-z0-9 ]", " ", (note or "").lower())
    new_key = re.sub(r"\s+", " ", new_key).strip()
    if not new_key:
        return
    for e in memory.get("log", []):
        old_key = re.sub(r"[^a-z0-9 ]", " ", e.get("note", "").lower())
        old_key = re.sub(r"\s+", " ", old_key).strip()
        if old_key == new_key:
            e["date"] = datetime.now().strftime("%Y-%m-%d %H:%M")   # refresh recency only
            save_memory(memory)
            return
    memory["log"].append({"date": datetime.now().strftime("%Y-%m-%d %H:%M"), "note": note})
    save_memory(memory)
    jarvis_observe(note)   # mirror into Jarvis's own Obsidian folder

def auto_remember(user_text, reply):
    """Background: decide if this exchange contains a durable fact worth saving.
    Runs in a daemon thread so it never blocks the conversation."""
    def worker():
        try:
            r = anthropic_client.messages.create(
                model=FAST_MODEL, max_tokens=50,
                system=("Decide if this exchange reveals an IMPORTANT, lasting fact about Engineer Bassam "
                        "that would matter weeks from now — a real preference, a goal, an ongoing project, "
                        "a firm decision, a relationship, or a concrete deadline. Be STRICT: most chat has "
                        "nothing worth saving. Do NOT save: transient actions ('opened X', 'played a song'), "
                        "negations or non-facts ('not doing X', 'doesn't want Y'), one-off questions, moods, "
                        "or anything vague. Reply with ONLY a clean third-person fact under 15 words "
                        "(e.g. 'Bassam has an exam next Tuesday', 'Bassam prefers dark mode'), or EXACTLY NONE."),
                messages=[{"role": "user", "content": f"Bassam said: {user_text}\nJarvis replied: {reply}"}]
            )
            fact = r.content[0].text.strip()
            low = fact.lower()
            # reject NONE, explanations, negations, and anything that isn't a clean durable fact
            bad = ("none" in low[:8] or "doesn't" in low or "does not" in low or "no durable" in low
                   or "transient" in low or "conversation" in low or "i don't have" in low
                   or "fragment" in low or "unclear" in low or "incomplete" in low
                   or low.startswith(("not ", "no ", "isn't", "is not", "won't", "wont", "didn't", "didnt"))
                   or " not " in low or "no longer" in low or "nothing " in low or low.endswith("?"))
            if fact and not bad and 8 < len(fact) < 160 and "\n" not in fact:
                existing = {e.get("note", "").lower() for e in memory["log"]}
                if low not in existing:
                    remember(fact)   # writes to Obsidian (About Bassam.md) + json backup
                    print(f"[memory saved: {fact}]")
        except Exception:
            pass
    threading.Thread(target=worker, daemon=True).start()

PLANS_DIR = os.path.join(OBSIDIAN_VAULT, "Business Plans")
pending_idea = {"idea": None}

def handle_business_idea(user_input):
    r = strong_create(
        max_tokens=700,
        system=("You are Jarvis, a sharp, honest startup analyst — never a yes-man. Analyze Engineer "
                "Bassam's business idea critically: challenge weak assumptions and name the real risks. "
                "Give a tight spoken analysis — ONE short sentence each for: Problem, Target Customer, "
                "Revenue Potential, Difficulty, Risks, Competition, Time To Build, Suggested MVP. "
                "No markdown symbols, conversational. End your reply with EXACTLY this on its own line: "
                "SCORE: N  (where N is an integer 1-10 for how strong the idea is)."),
        messages=[{"role": "user", "content": user_input}]
    )
    text = r.content[0].text.strip()
    # pull the score and strip the SCORE: line out of what we speak
    m = re.search(r"SCORE:\s*(\d{1,2})", text, re.I)
    score = int(m.group(1)) if m else 0
    spoken = re.sub(r"\n?\s*SCORE:\s*\d{1,2}.*$", "", text, flags=re.I | re.S).strip()
    if score >= 7:
        # strong idea -> offer to build the plan
        pending_idea["idea"] = user_input
        pending_action["action"] = "build_plan"
        return f"{spoken} I'd score that a {score} out of 10. Want me to build the full implementation plan, Engineer Bassam?"
    # weak idea -> be honest, no upsell to build
    pending_action["action"] = None
    return f"{spoken} Honestly that's about a {score} out of 10, Engineer Bassam — I wouldn't build it as-is."

def build_plan():
    idea = pending_idea.get("idea") or ""
    r = strong_create(
        max_tokens=2500,
        system=("You are Jarvis, lead AI systems architect. Produce a COMPLETE implementation plan for "
                "Engineer Bassam's idea with these markdown sections: Product Requirements, Architecture, "
                "UI Design Plan, Database Design, Development Roadmap, Go-To-Market Plan. Be concrete, "
                "specific, and buildable."),
        messages=[{"role": "user", "content": idea}]
    )
    plan = r.content[0].text
    try:
        os.makedirs(PLANS_DIR, exist_ok=True)
        name = (re.sub(r"[^\w ]", "", idea)[:40].strip() or "Plan")
        path = os.path.join(PLANS_DIR, f"{name}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"# Business Plan\n\n> Idea: {idea}\n\n{plan}\n")
        return ("Done, Engineer Bassam. The full plan — requirements, architecture, UI, database, roadmap, "
                "and go-to-market — is in your Obsidian under Business Plans. Want me to begin building?")
    except Exception as e:
        return f"Plan's ready but I couldn't save it: {e}"

ACTION_VERBS = ["open", "close", "quit", "kill", "play", "pause", "mute", "unmute", "skip",
                "next", "previous", "send", "email", "reply", "respond", "remind", "remember to",
                "search", "google", "look up", "look it up", "lock", "restart", "shut down",
                "shutdown", "screenshot", "scroll", "copy", "paste", "save", "maximize",
                "minimize", "take a note", "note ", "set "]

def _is_command_clause(c):
    """True if a clause starts with an action verb (after stripping connectors/filler)."""
    c = re.sub(r"^(and then |and |then |also |can you |could you |would you |please |now |go ahead and |go )+",
               "", c.strip())
    return any(c.startswith(v) for v in ACTION_VERBS)

def _drain(res):
    """Collapse a string OR a streaming generator into a final string."""
    if isinstance(res, str):
        return res
    try:
        return "".join(list(res)).strip()
    except Exception:
        return ""

def _tool_set_reminder(when="", message=""):
    """Tool binding: parse + schedule a reminder through the existing reminder pipeline."""
    txt = f"remind me {when} to {message}".strip().lower()
    try:
        parsed = parse_reminder(txt)
    except Exception:
        parsed = None
    if parsed and parsed[0] == "set":
        return _drain(schedule_reminder(parsed[1], parsed[2]))
    return "I couldn't work out the timing for that reminder."

def _tool_draft_email(to="", subject="", body=""):
    """Tool binding: STAGE an email only — never auto-send. Bassam still confirms with 'send it'."""
    try:
        return _drain(_stage_email(body or subject, to, subject or None))
    except Exception as e:
        return f"Couldn't draft that email: {e}"

def _smart_dispatch():
    """Map tool names -> real Jarvis actions for the (flag-gated) tool-use loop. Side effects are
    therefore opt-in. Names resolve at call time, so definition order vs. handlers doesn't matter."""
    return {
        "open_app":      lambda name="": _drain(handle_open(f"open {name}".lower())) or f"Opening {name}.",
        "close_app":     lambda target="": _drain(handle_close(f"close {target}".lower())) or f"Closing {target}.",
        "play_music":    lambda query="": _drain(handle_spotify(f"play {query}", f"play {query}".lower())),
        "control_media": lambda action="": _drain(handle_media(action.lower())),
        "set_volume":    lambda level="": _drain(handle_volume(
            level.lower() if level.lower() in ("up", "down", "mute", "unmute", "max")
            else f"set volume to {level}".lower())),
        "web_search":    lambda query="": _drain(handle_web_search(query, query.lower())),
        "read_screen":   lambda question="what's on the screen": _drain(vision_answer(question)),
        "set_reminder":  _tool_set_reminder,
        "take_note":     lambda text="": _drain(handle_note(f"take a note that {text}",
                                                            f"take a note that {text}".lower())),
        "run_agent":     lambda agent="", task="": _drain(run_agent(agent, task)),
        "draft_email":   _tool_draft_email,
        "get_time":      lambda: _drain(handle_time("")),
        "system_status": lambda: _drain(system_status()),
    }

def _command_intended(kind, user_input):
    """Context-aware gate for over-eager content commands (remember / note / plan): decide whether
    Bassam is ACTUALLY issuing the command or just using the word casually ("do you remember when…",
    "I just thought of something funny"). Cheap heuristics first (no API), then a fast Haiku call
    that reads today's conversation. Per Bassam's rule: when genuinely unsure, default to NO so
    Jarvis never does the wrong thing — he'll just chat instead."""
    t = (user_input or "").lower()

    if kind == "remember":
        # explicit imperative -> definitely a command (checked FIRST so it beats casual substrings)
        if any(p in t for p in ["remember that ", "remember this", "please remember", "just remember",
                                "remember my ", "remember i ", "remember for me", "can you remember",
                                "could you remember", "i need you to remember", "you need to remember",
                                "make sure to remember", "remember the following", "remember:"]):
            return True
        # rhetorical / recollection / idiom -> NOT a save-this command
        if any(p in t for p in ["do you remember", "i don't remember", "i dont remember",
                                "can't remember", "cant remember", "don't remember", "dont remember",
                                "remember when", "remember how", "remember that time",
                                "remember the time", "remember me to", "if you remember",
                                "you don't remember", "you dont remember"]):
            return False

    if kind == "note":
        if any(p in t for p in ["take a note", "note that", "note this", "write this down", "write down",
                                "save this", "save that", "save it to my notes", "add to my notes",
                                "add this to my ideas", "put this in my notes", "put that in my notes",
                                "to my random ideas", "to my notes", "in my notes", "in obsidian",
                                "to obsidian", "i have an idea", "i've got an idea", "ive got an idea",
                                "here's an idea", "heres an idea", "save my idea", "save this idea",
                                "save that idea", "capture this idea", "store this idea", "jot"]):
            return True

    desc = {
        "remember": "asking Jarvis to SAVE a durable fact or preference to long-term memory",
        "note": "asking Jarvis to SAVE an idea/thought to his notes",
        "plan": "asking Jarvis to CREATE a concrete plan or roadmap right now",
    }.get(kind, f"issuing the '{kind}' command")
    try:
        convo = read_convo_today(8)
    except Exception:
        convo = ""
    try:
        r = anthropic_client.messages.create(
            model=FAST_MODEL, max_tokens=4,
            system=("You classify INTENT for a voice assistant named Jarvis. The user might be "
                    f"{desc}, OR just using that word casually/rhetorically in conversation. "
                    "Reply EXACTLY one word: YES if it's a real command to do that action now, or "
                    "NO if it's casual, rhetorical, hypothetical, or a question. Use the "
                    "conversation context. When unsure, answer NO."),
            messages=[{"role": "user", "content":
                       (f"Recent conversation:\n{convo}\n\n" if convo else "")
                       + f"Latest message: {user_input}\n\nIs this a real '{kind}' command? YES or NO."}]
        )
        return r.content[0].text.strip().upper().startswith("Y")
    except Exception:
        return False   # safe default: chat instead of acting on a guess

def think_stream(user_input, allow_split=True):
    """Returns an iterator of text tokens (streaming) OR a plain string for instant replies."""
    t = user_input.lower().strip()

    # QUIET — stop talking immediately and say nothing back.
    # Guard against negations: "don't stop talking" / "keep talking" must NOT silence him.
    negated_quiet = any(n in t for n in ["don't stop", "dont stop", "do not stop", "keep talking",
                                         "keep going", "don't be quiet", "dont be quiet"])
    if not negated_quiet and (
            t in ("shut up", "be quiet", "quiet", "stop talking", "shush", "silence", "enough",
                  "shut up jarvis", "quiet jarvis", "stop it", "be quiet for a sec")
            or any(p in t for p in ["shut up", "be quiet", "stop talking", "shut it"])):
        interrupt_event.set()
        pending_action["action"] = None   # also drop any pending question
        return ""   # no spoken response

    # NAME ACKNOWLEDGMENT — just "Jarvis" (or a greeting to him) -> ready, like a chief of staff.
    if t.strip().rstrip(".!?") in ("jarvis", "hey jarvis", "yo jarvis", "okay jarvis", "ok jarvis",
                                   "hi jarvis", "hello jarvis", "you there jarvis", "jarvis you there",
                                   "are you there"):
        return "Yes, Engineer Bassam?"

    # SHOW / HIDE the live terminal — it runs hidden in the background; pull it up on demand.
    if any(p in t for p in ["show your terminal", "show the terminal", "open your terminal",
                            "open the terminal", "show your console", "open your console",
                            "show me your terminal", "show me the terminal", "bring up your terminal",
                            "bring up the terminal", "pull up your terminal", "show the console",
                            "open the console", "show your logs", "show me the logs"]):
        _toggle_console("show")
        return ("Bringing up my terminal, Engineer Bassam — just hide it when you're done; don't close "
                "the window or you'll stop me, though I'd be back within two minutes.")
    if any(p in t for p in ["hide your terminal", "hide the terminal", "hide your console",
                            "hide the console", "put the terminal away", "tuck the terminal away",
                            "close the terminal view", "minimize your terminal", "hide your logs"]):
        _toggle_console("hide")
        return "Terminal tucked away, Engineer Bassam."

    # SELF-REPAIR — Jarvis edits his OWN code via Claude Code, then restarts himself.
    # Must come before SELF-RESTART so "fix yourself" repairs (not just reloads).
    if any(p in t for p in ["fix yourself", "fix your code", "fix your own", "fix your routing",
                            "fix your bug", "fix your issue", "fix your mistake", "repair yourself",
                            "debug yourself", "patch yourself", "update your code", "go fix yourself",
                            "fix this in your code", "fix that in your code", "fix your problem"]):
        if IS_TELEGRAM:
            return "I can repair myself, but only from my desktop where I actually run, Engineer Bassam — tell me out loud there."
        return handle_self_fix(user_input, t)

    # WHAT'S NEW — Jarvis reports his own recent changes in plain English. BEFORE self-restart
    # (so "did you update yourself?" doesn't reload him) and before web search (so "latest" isn't
    # sent to a web lookup). These are all questions, never restart commands.
    if any(p in t for p in ["your latest update", "your latest updates", "your recent update",
                            "your recent updates", "your new update", "your updates",
                            "what did you fix", "what have you fixed", "what did you just fix",
                            "what did you update", "what did you change about yourself", "what have you changed",
                            "what's new with you", "whats new with you", "what is new with you",
                            "did you fix yourself", "did you update yourself", "what have you improved",
                            "what's different about you", "whats different about you", "what can you do now",
                            "tell me your updates", "what did you change about you", "what's your latest"]):
        return handle_updates(t)

    # SELF-RESTART — reload latest code (fixes "running old version")
    if any(p in t for p in ["restart yourself", "reload yourself", "update yourself",
                            "restart jarvis", "reload jarvis", "reboot yourself", "refresh yourself"]):
        if IS_TELEGRAM:
            return "I can only reload myself from the desktop, Engineer Bassam — do it there and I'll come back fresh."
        _restart_jarvis()
        return ""

    # EMAIL send requires an EXACT confirmation — an ambient "yes" must never send mail
    if pending_action["action"] == "send_email":
        if t.strip().rstrip(".!?") in ("send it", "yes send it", "yes send", "confirm send",
                                       "send the email", "send", "confirm", "send email"):
            return execute_pending()
        # anything else abandons the draft so the user is never trapped
        pending_action["action"] = None
        pending_email.clear()
        if any(c in t for c in ["cancel", "no", "nope", "don't", "do not", "discard", "scrap", "stop"]):
            return "Okay, I didn't send it, Engineer Bassam."
        # otherwise fall through and treat this as a brand-new request

    # AM/PM clarification for an ambiguous reminder time
    if pending_action["action"] == "clarify_ampm":
        hour, minute, rmsg = pending_action["value"]
        said_pm = any(w in t for w in ["pm", "p.m", "evening", "afternoon", "tonight", "night"])
        said_am = any(w in t for w in ["am", "a.m", "morning"])
        if said_pm or said_am:
            pending_action["action"] = None
            if said_pm and hour < 12: hour += 12
            if said_am and hour == 12: hour = 0
            return schedule_reminder(_delay_until(hour, minute), rmsg)
        pending_action["action"] = None   # not an am/pm answer -> drop it, process normally

    # EMAIL recipient follow-up — Jarvis asked "who to?", this turn answers it
    if pending_action["action"] == "email_recipient":
        if any(c in t for c in ["cancel", "never mind", "nevermind", "forget it", "don't", "stop"]):
            pending_action["action"] = None
            return "Okay, cancelled, Engineer Bassam."
        instr = pending_action["value"]
        to, subj_prefix = _resolve_recipient(user_input, t)
        if to:
            pending_action["action"] = None
            return _stage_email(instr, to, subj_prefix)
        return "I still need a recipient, Engineer Bassam — say an email address, or just 'myself'."

    # confirmations
    if pending_action["action"] and any(x in t for x in ["yes", "yeah", "do it", "go ahead", "confirm"]):
        return execute_pending()
    if pending_action["action"] and any(x in t for x in ["no", "cancel", "stop", "don't"]):
        pending_action["action"] = None
        return "Cancelled, Engineer Bassam."

    # MULTI-INTENT — "open youtube and play music", "reply to them and close the tab".
    # Only splits when EVERY part is independently an action command, so normal chat
    # ("salt and pepper", "I went out and ate") is never broken apart. If a clause needs
    # confirmation (an email draft), stop there and keep it pending.
    if allow_split and not pending_action["action"] and "?" not in user_input:
        parts = [p.strip() for p in re.split(r"(?i)\s+and then\s+|\s+and\s+|\s*,\s*then\s+|\s*;\s*", user_input)
                 if p.strip()]
        if len(parts) >= 2 and all(_is_command_clause(p.lower()) for p in parts):
            replies = []
            for p in parts:
                replies.append(_drain(think_stream(p, allow_split=False)))
                if pending_action["action"]:   # a clause is awaiting confirmation -> stop here
                    break
            replies = [r for r in replies if r]
            return " ".join(replies) if replies else ""

    # MEMORY SYSTEM — issues, decisions, project scaffolding, master-memory review.
    ms = handle_memory_system(user_input, t)
    if ms:
        return ms

    # AGENTS / EMPLOYEES — Jarvis dispatches a specialist agent (defined by an Obsidian text file).
    # Fires on "agent/employee/team" wording, or an explicit "ask/have/use my <known-agent>".
    if ("agent" in t or "employee" in t or "your team" in t or "who works for you" in t
            or "your roster" in t
            or any(p in t for p in ["delegate", "assign this", "assign it", "who should handle",
                                    "who should do", "which agent", "best agent for", "right agent",
                                    "hand this off", "hand it off", "whose job", "get the right agent",
                                    "put an agent", "one of your agents", "have an agent", "delegate this"])
            or (re.search(r"\b(ask|tell|have|get|use|put)\s+(my|the|your)\b", t) and _mentions_known_agent(t))
            or (any(p in t for p in ["know", "ideas", "idea", "expertise", "learned", "memory"])
                and _mentions_known_agent(t))
            or _mentions_known_agent(t)):
        r = handle_agents(user_input, t)
        if r:
            return r

    # BUILD STATUS — "is the build done?", "how's the build?", "build status"
    if any(p in t for p in ["build status", "is the build done", "is the build finished",
                            "how's the build", "hows the build", "did the build finish", "is it built yet",
                            "build finished", "build done yet", "status of the build", "how is the build"]):
        return build_status()

    # TAKE CONTROL / BUILD — hand real work to Claude Code. Checked EARLY (before open/media/
    # email) so substring collisions like "reSUME"->media or "eMAIL"->send can't steal a build
    # command. "Take control and build X", "build me an app", "automate my Y", etc.
    if is_build_request(t):
        return handle_claude_code(user_input, t)

    # STRIPE / MONEY
    if any(w in t for w in ["sales", "revenue", "stripe", "how much did i make",
                            "how much money", "earnings", "any money"]):
        return stripe_summary()

    # LIST reminders
    if any(p in t for p in ["my reminders", "any reminders", "what reminders", "list reminders",
                            "what did i ask you to remind", "pending reminders"]):
        pend = pending_reminders()
        if not pend:
            return "No pending reminders, Engineer Bassam."
        items = "; ".join(r.get("message", "") for r in pend[:5])
        return f"You have {len(pend)}: {items}."

    # REMINDERS & TIMERS  ("remember to ..." is a reminder, not a memory note)
    if (any(p in t for p in ["remind me", "set a timer", "set a reminder", "set an alarm",
                             "wake me", "timer for", "alarm for", "reminder"])
            or re.search(r"\bremember to\b", t)):
        parsed = parse_reminder(t)
        if parsed and parsed[0] == "set":
            return schedule_reminder(parsed[1], parsed[2])
        if parsed and parsed[0] == "ambiguous":
            pending_action["action"] = "clarify_ampm"
            pending_action["value"] = (parsed[1], parsed[2], parsed[3])
            return f"Morning or evening, Engineer Bassam? When should I remind you about {parsed[3]}?"
        if parsed and parsed[0] == "bad":
            return "I didn't catch the time, Engineer Bassam — try 'at 7 pm' or 'in 20 minutes'."
        return "When should I remind you, Engineer Bassam? Say something like 'in 20 minutes', 'at 7 pm', or 'tomorrow'."

    # TIME / DATE — but not when it's part of a coding/hypothetical question
    time_q = any(p in t for p in ["what time", "what's the time", "what is the time", "current time",
                                  "time is it", "the time", "what's the date", "what is the date",
                                  "what day is it", "what day is", "today's date", "what's today",
                                  "day of the week", "tell me the time", "check the time"])
    not_coding = not any(w in t for w in ["what if", "if today", "if the date", "let's say", "suppose",
                                          "code", "variable", "datetime", "equals", "function", "string", "input"])
    if time_q and not_coding:
        return handle_time(t)

    # SYSTEM STATUS
    if any(w in t for w in ["system status", "pc status", "how's the pc", "how is the pc",
                            "cpu", "memory usage", "ram usage", "battery", "how's my computer"]):
        return system_status()

    # POWER — lock / sleep / restart / shutdown / log off
    if any(w in t for w in ["lock", "sleep", "suspend", "restart", "reboot", "shut down",
                            "shutdown", "turn off", "turn it off", "power off", "log off",
                            "log out", "log me off", "log me out", "logoff", "sign out"]):
        r = handle_power(t)
        if r:
            return r

    # CLOSE / QUIT — actually closes tabs, windows, apps. Skip when this is really an
    # email/reply ("reply to that saying I quit") so a stray "quit" doesn't close a window.
    if (any(re.search(rf"\b{v}\b", t) for v in ["close", "quit", "kill"])
            and not any(w in t for w in ["repl", "respond", "email", "e-mail", "send"])):
        r = handle_close(t)
        if r:
            return r

    # WEB SEARCH — anchored to EXPLICIT search intent so it can't hijack questions about
    # the user's own life ("my research paper is due" must stay chat). Bare "research" is
    # gone; "research X" only counts as a leading command. "look it up"/"google" kept.
    web_cues = ["search the web", "search online", "web search", "look it up", "look that up",
                "look up", "look online", "on the internet", "google ", "google it",
                "find out about", "find information", "what's the latest", "what is the latest",
                "whats the latest", "search for", "do a search"]
    if any(p in t for p in web_cues) or t.startswith("research ") or t.startswith("google "):
        return handle_web_search(user_input, t)

    # OBSIDIAN NOTE / IDEA CAPTURE — save what Bassam tells me into his Random Ideas.
    # Skip when it's actually an email ("email myself the notes") or a business-idea ANALYSIS
    # request (that goes to the analyzer below, not the notes).
    note_is_email = (("email" in t or "e-mail" in t)
                     and any(c in t for c in ["send", "myself", "to me", "compose", "shoot", "draft"]))
    note_is_business = any(p in t for p in ["business idea", "startup idea", "evaluate this idea",
                           "is this a good idea", "analyze this idea", "validate this idea",
                           "rate this idea", "thoughts on this idea", "what do you think of this idea",
                           "good business", "score this idea"])
    note_triggers = [
        "note", "jot", "write down", "write this down", "save this", "save that",
        "capture this", "log this", "add this to my ideas", "put this in my notes",
        "add an idea", "new idea", "to my random ideas", "remember this idea",
        "random idea", "random ideas", "in my notes", "in the notes", "to my notes",
        "in obsidian", "to obsidian", "put it in my notes", "put that in my notes",
        "add to my notes", "save it to my notes", "note it down", "add them to",
        # natural idea-sharing — capture it into Random Ideas
        "i have an idea", "i've got an idea", "ive got an idea", "i got an idea",
        "here's an idea", "heres an idea", "got an idea", "i have a new idea", "got a new idea",
        "save my idea", "save this idea", "save that idea", "add my idea", "my idea is",
        "remember my idea", "quick idea", "random thought", "i just thought of",
        "thought of an idea", "an idea i have", "capture my idea", "capture this idea",
        "store this idea", "store my idea", "this idea i have", "idea i want to save",
        "write this idea", "jot this idea", "save an idea", "note this idea"]
    if (not note_is_email and not note_is_business and any(p in t for p in note_triggers)
            and _command_intended("note", user_input)):
        r = handle_note(user_input, t)
        if r:
            return r

    # EMAIL: open a link from an email, or read an email's body — before generic open.
    # Broadened: "open <anything> from my email" works for ANY topic, opened with no
    # extra confirmation. A meeting/transactional keyword alone (e.g. "open my interview")
    # is enough; a generic topic also fires when email/gmail is mentioned.
    email_kw = _email_keyword(t)
    mentions_mail = any(w in t for w in ["email", "e-mail", "gmail", "my mail"])
    wants_link = any(w in t for w in ["link", "join"])
    open_verb_e = any(v in t for v in ["open", "pull up", "get", "take me to", "bring up", "go to", "show me", "join"])
    email_link_intent = (
        (open_verb_e and email_kw and (mentions_mail or email_kw in MEETING_KEYWORDS))
        or (wants_link and mentions_mail)
        or any(p in t for p in ["link in my email", "link from my email", "link out of", "get the link",
                                "open the link", "join the meeting", "meeting link", "zoom link", "interview link"])
    )
    if email_link_intent:
        return handle_email_link(user_input, t)
    if (("read" in t or "what does" in t or "what's in" in t or "what is in" in t or "summarize" in t)
            and any(w in t for w in ["email", "gmail", "the mail", "message from"])):
        res = find_email(_email_keyword(t))
        if res and "error" not in res:
            return _stream_with_context(user_input,
                f"[Email from {res['from']}, subject: {res['subject']}]\n{res['body'][:2500]}")
        return "I couldn't find that email, Engineer Bassam."

    # SPOTIFY playback by intent (song, artist, playlist, liked) — before generic open
    spot_extra = re.sub(r"\b(play|open|on|spotify|the|please|my)\b", " ", t).strip(" .?")
    spotify_intent = ("youtube" not in t) and (
        ("spotify" in t and spot_extra)
        or "liked song" in t
        or (re.search(r"\bplay\b", t) and " by " in t)
        or (re.search(r"\bplay my\b", t) and any(g in t for g in
            ["playlist", "rap", "pop", "chill", "workout", "gym", "study", "songs",
             "music", "hype", "sad", "party", "jazz", "lofi", "lo-fi", "focus", "sleep", "hip hop"]))
        or any(p in t for p in ["play music", "play some music", "put on music", "put on some music",
                                "play songs", "play some songs", "play tunes", "play some tunes",
                                "play something"])
        # playlist commands that don't start with "play": put back / keep me in / switch to /
        # go back to my <name> playlist, and "what playlists do I have"
        or ("playlist" in t and any(v in t for v in
            ["put back", "put on", "keep me in", "keep playing", "switch", "change", "go back",
             "back to", "return", "resume", "start", "what", "which", "list", "see", "my", "name", "read"]))
    )
    if spotify_intent:
        r = handle_spotify(user_input, t)
        if r:
            return r

    # YOUTUBE smart actions (play a song/video, search, channel) — before generic open
    if "youtube" in t and any(v in t for v in ["play", "search", "look up", "look for",
                                               "find", "watch", "channel", "put on"]):
        return youtube_action(user_input, t)

    # OPEN / LAUNCH / SEARCH — authoritative, actually performs the action.
    # Word-boundary matched so "search" never fires inside "re-SEARCH", "play" inside
    # "dis-PLAY", etc. (substring collisions were the #1 source of misroutes).
    open_verbs = ["open", "go to", "launch", "pull up", "play", "bring up", "take me to", "show me", "search"]
    has_open_verb = any(re.search(rf"\b{re.escape(v)}\b", t) for v in open_verbs)
    # Don't let a stray open-verb ("the LAUNCH plan", "SEND off") hijack a clear email send
    # into opening Gmail. A real send falls through to the SEND/REPLY block below.
    likely_send = (bool(re.search(r"\bemail\s+[a-z@]", t))
                   or (("email" in t or "e-mail" in t)
                       and any(c in t for c in ["send", "write", "compose", "draft", "shoot",
                                                "myself", "to me", "fire off"])))
    if has_open_verb and not likely_send:
        r = handle_open(t)
        if r:
            return r
        r = handle_file(t)   # not a website/app? try opening a local file
        if r:
            return r

    # SEND / REPLY email — before read. Broad intent detection.
    if "'s email is" in t or " email is " in t:
        return handle_email_send(user_input, t)
    email_mentioned = "email" in t or "e-mail" in t
    has_addr = bool(re.search(r"[\w.\-]+@[\w.\-]+\.\w+", user_input))
    is_reply = ("repl" in t or "respond" in t) and any(w in t for w in ["email", "that", "him", "her", "them", "back", " to "])
    send_cues = ["send", "write", "compose", "shoot", "draft", "fire off", "type up", "send off"]
    has_send_cue = any(c in t for c in send_cues) or "myself" in t or "to me" in t
    # "email" used as a verb: "email my professor", "email alice" — but NOT when "email"
    # is a NOUN ("email from school", "the email about X") or addressed to Claude.
    email_as_verb = bool(re.search(r"\bemail\s+(?!me\b|is\b|address|inbox|from\b|about\b|in\b|came\b)[a-z@]", t))
    # "email from/about X" reads like a NOUN reference — but a send cue ("send an email about X")
    # means it's a real send, so a send cue overrides the read-guard.
    reading_noun = bool(re.search(r"\bemail\s+(from|about|in|came)\b", t)) and not has_send_cue
    send_intent = (not reading_noun and "claude" not in t and (
                       is_reply
                       or email_as_verb
                       or (email_mentioned and any(c in t for c in send_cues))
                       or (has_addr and (any(c in t for c in send_cues) or email_mentioned))
                       or (t.startswith("email ") and not any(t.startswith(x) for x in ["email me", "email is", "email from"]))))
    if send_intent:
        r = handle_email_send(user_input, t)
        if r:
            return r

    # VOLUME — precise system volume (up/down/set %/mute) — before media keys
    vol_gate = ("volume" in t or "louder" in t or "quieter" in t or "unmute" in t
                or (("audio" in t or "sound" in t) and any(w in t for w in
                    ["up", "down", "louder", "quieter", "raise", "lower", "increase",
                     "decrease", "max", "full", "half", "mute", "set"]))
                or any(p in t for p in ["turn it up", "turn it down", "turn up the", "turn down the",
                    "turn the volume", "turn the audio", "raise the", "lower the", "max volume",
                    "full volume", "half volume", "make it louder", "make it quieter"])
                or bool(re.search(r"\b\d{1,3}\s*(?:percent|%)", t))
                # "make it 50" only counts as volume when volume/sound is the subject —
                # "make it 50 pushups" must stay chat, not set the speakers to 50%.
                or (("make it" in t or "set it to" in t)
                    and bool(re.search(r"\d", t))
                    and any(w in t for w in ["volume", "sound", "audio", "loud", "percent", "%"]))
                or (t.strip() in ("mute", "unmute")))
    if vol_gate:
        r = handle_volume(t) or handle_media(t)   # pycaw, with media-key fallback
        if r:
            return r

    # MEDIA control — play/pause, next, prev, skip seconds
    if any(w in t for w in ["pause", "resume", "unpause", "next track", "next song", "skip",
                            "previous", "last song", "rewind", "fast forward", "play"]):
        r = handle_media(t)
        if r:
            return r

    # KEYBOARD / MOUSE control — type text, press keys, fullscreen, click, scroll
    if any(w in t for w in ["type ", "full screen", "fullscreen", "press ", "hit ", "select all",
                            "copy that", "copy this", "copy it", "copy the", "paste", "cut that",
                            "undo", "redo", "save it", "save this", "save the", "refresh", "reload",
                            "new tab", "reopen tab", "switch window", "alt tab", "minimize", "maximize",
                            "show desktop", "task manager", "zoom in", "zoom out", "go forward",
                            "find on page", "page down", "page up", "scroll", "double click",
                            "right click", "click", "move the mouse", "move mouse", "move cursor",
                            "scroll to top", "scroll to bottom", "backspace", "delete that"]):
        r = handle_control(t, user_input)
        if r:
            return r

    # READ email — only when NOT an open request and NOT a Claude handoff
    if (not has_open_verb and "claude" not in t
            and any(w in t for w in ["email", "inbox", "unread", "my mail", "any mail", "new mail"])):
        data = get_emails()
        return _stream_with_context(user_input, f"[Inbox]\n{data}")

    if any(w in t for w in ["screen", "see this", "see my", "see the", "what is this", "what's this",
                            "what am i", "looking at", "look at", "look here", "this code", "this error",
                            "what's wrong", "fix this", "what do you see", "can you see", "what's on",
                            "read this", "read my screen", "read the screen", "this page", "on my display",
                            "describe this", "what does this say", "help me with this", "what is on my",
                            "see what i", "whats on my screen", "look at my"]):
        ans = vision_answer(user_input)
        return ans

    if any(w in t for w in ["scrape", "read this page", "summarize this site"]):
        url = next((w for w in user_input.split() if w.startswith("http")), None)
        if url:
            return _stream_with_context(user_input, f"[Page content]\n{scrape(url)}")
        return "Give me the URL, Engineer Bassam."

    # LEARN FROM OBSIDIAN — read Bassam's notes (read-only) to know more about him
    if any(p in t for p in ["read my obsidian", "learn about me from my notes", "read my notes",
                            "go through my obsidian", "study my notes", "read my vault",
                            "learn from my notes", "get to know me from my notes"]):
        return learn_from_vault()


    # BUSINESS IDEA analysis (uses the strong model)
    if any(p in t for p in ["business idea", "startup idea", "what do you think of this idea",
                            "evaluate this idea", "is this a good idea", "my business idea",
                            "idea for a business", "idea for a startup", "analyze this idea",
                            "validate this idea", "rate this idea", "thoughts on this idea"]):
        return handle_business_idea(user_input)

    if ("remember" in t and "remember this idea" not in t
            and _command_intended("remember", user_input)):
        # understand context and pull out a clean durable fact, don't store raw words
        try:
            r = anthropic_client.messages.create(
                model=FAST_MODEL, max_tokens=60,
                system=("Engineer Bassam EXPLICITLY asked you to remember something — so capture it "
                        "unless he literally gave no content. Rewrite it as ONE short clean line in "
                        "third person about Bassam (e.g. 'Bassam has an exam next Tuesday', "
                        "'Bassam prefers morning meetings'). No preamble. Reply EXACTLY NONE only if there is "
                        "no actual thing to remember (e.g. he just said 'remember')."),
                messages=[{"role": "user", "content": user_input}]
            )
            fact = r.content[0].text.strip()
        except Exception:
            fact = user_input.split("remember", 1)[1].strip()
        if not fact or fact.upper().startswith("NONE"):
            return "What should I remember, Engineer Bassam?"
        remember(fact)
        return "Got it, I'll remember that, Engineer Bassam."

    # default: attach the screen ONLY when the request pairs a deictic ("this"/"here"/
    # "that") with a VISUAL verb, or names the screen directly. Bare "this"/"fix"/"here"
    # in ordinary chat ("this is funny", "I'll do this later") must NOT grab a screenshot.
    visual_phrases = ["on my screen", "on the screen", "on my display", "look at this",
                      "look at that", "look here", "see this", "see that", "what's on",
                      "whats on", "read this", "read the screen", "what do you see",
                      "what's wrong with this", "whats wrong with this", "what is this on",
                      "help me with this", "help me here", "check this out", "look at my",
                      "what should i click", "which one do i", "is this right", "does this look"]
    has_deictic = any(d in t for d in ["this", "that", "here", "screen"])
    visual_verb = any(v in t for v in ["look", "see", "screen", "read", "click", "show me what",
                                       "what's on", "whats on", "wrong with"])
    if any(p in t for p in visual_phrases) or (has_deictic and visual_verb):
        return _stream_with_screen(user_input)
    # Tool-use (function-calling) fallback — ON by default (jarvis_disable_smart_tools.flag to turn
    # off). Lets the
    # model DECIDE + CHAIN actions for novel/compound requests. Triaged first so PURE CHAT never
    # pays the tool-loop cost (it stays streamed on the cheap model); only action-like requests
    # enter the loop. ANY failure or empty result falls straight through to ordinary streamed
    # chat, so this can never make Jarvis go silent.
    if _smart_tools_on():
        try:
            if _smart.needs_action(user_input):
                recent = [m for m in conversation_history[-8:]
                          if isinstance(m.get("content"), str)]
                while recent and recent[0].get("role") != "user":   # API needs a user-first history
                    recent.pop(0)
                out = _smart.run_tools(anthropic_client, AGENT_FALLBACK, live_system_prompt(user_input),
                                       user_input, _smart_dispatch(), max_steps=5,
                                       fallback_model=FAST_MODEL, history=recent)
                if out and out.strip():
                    # record the exchange so follow-ups ("what did you just do?") have context
                    conversation_history.append({"role": "user", "content": user_input})
                    conversation_history.append({"role": "assistant", "content": out})
                    _trim_history()
                    return out
        except Exception as e:
            print(f"[tool-use fallback -> chat: {e}]")
    return _stream_with_context(user_input)

MAX_HISTORY = 20   # keep ~10 recent exchanges; stops unbounded token growth / context-limit crashes

# Rolling session summary: turns that fall off the MAX_HISTORY window get COMPRESSED into this
# instead of vanishing, so Jarvis still remembers decisions/names/tasks from an hour ago.
# Updated in a background thread — adds zero latency to the conversation.
_rolling_summary = [""]

def _absorb_dropped_turns(dropped):
    try:
        lines = []
        for m in dropped:
            c = m.get("content")
            if not isinstance(c, str):
                c = "[screen image]"
            who = "Bassam" if m.get("role") == "user" else "Jarvis"
            lines.append(f"{who}: {c[:300]}")
        r = anthropic_client.messages.create(
            model=FAST_MODEL, max_tokens=220,
            system=("Maintain the running summary of an ongoing conversation between Engineer Bassam "
                    "and his assistant Jarvis. Merge the previous summary with the new exchanges into "
                    "ONE compact summary under 120 words. Preserve decisions, tasks, projects, names, "
                    "numbers, and open questions; drop pleasantries. No preamble — output only the summary."),
            messages=[{"role": "user", "content":
                       f"Previous summary:\n{_rolling_summary[0] or '(none yet)'}\n\nNew exchanges:\n"
                       + "\n".join(lines)}]
        )
        out = r.content[0].text.strip()
        if out:
            _rolling_summary[0] = out[:1200]
    except Exception:
        pass   # summary is best-effort; the convo file on disk is the real record

def _trim_history():
    """Cap conversation history and keep it starting on a user turn (API requirement).
    Dropped turns are absorbed into the rolling summary instead of being forgotten."""
    if len(conversation_history) > MAX_HISTORY:
        dropped = conversation_history[:-MAX_HISTORY]
        del conversation_history[:-MAX_HISTORY]
        threading.Thread(target=_absorb_dropped_turns, args=(dropped,), daemon=True).start()
    while conversation_history and conversation_history[0].get("role") != "user":
        conversation_history.pop(0)

def _stream_with_screen(user_input):
    shot = get_screenshot()
    conversation_history.append({"role": "user", "content": user_input})
    _trim_history()
    if shot:
        call_msgs = conversation_history[:-1] + [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": shot}},
            {"type": "text", "text": user_input}]}]
        model = VISION_MODEL          # screen reading needs vision
    else:
        call_msgs = conversation_history
        model = route_model(user_input)
    return _stream_gen(call_msgs, model, user_input)

def _stream_with_context(user_input, extra=None):
    content = user_input if not extra else f"{user_input}\n\n{extra}"
    conversation_history.append({"role": "user", "content": content})
    _trim_history()
    return _stream_gen(conversation_history, route_model(user_input), user_input)

def _stream_gen(call_msgs, model, user_input):
    heavy = model in (AGENT_MODEL, AGENT_FALLBACK, VISION_MODEL)
    max_tok = (1800 if heavy else 900) if IS_TELEGRAM else (500 if heavy else 200)

    def gen():
        collected = []
        use_model = model
        sys_prompt = live_system_prompt()   # read Obsidian memory fresh before responding
        # messages.stream() returns a context-manager; __enter__() yields the actual
        # MessageStream, which is the object that exposes .text_stream. (Iterating the
        # manager itself raises AttributeError — that was the streaming crash.)
        try:
            stream_cm = anthropic_client.messages.stream(
                model=use_model, max_tokens=max_tok, system=sys_prompt, messages=call_msgs)
            stream = stream_cm.__enter__()
        except Exception:
            use_model = AGENT_FALLBACK if model == AGENT_MODEL else FAST_MODEL
            stream_cm = anthropic_client.messages.stream(
                model=use_model, max_tokens=max_tok, system=sys_prompt, messages=call_msgs)
            stream = stream_cm.__enter__()
        try:
            for txt in stream.text_stream:
                collected.append(txt)
                yield txt
        finally:
            try: stream_cm.__exit__(None, None, None)
            except Exception: pass
        conversation_history.append({"role": "assistant", "content": "".join(collected)})
        _trim_history()
    return gen()

def draft_email(instruction, to_hint="", context=""):
    """Use the model to turn a spoken instruction into subject + body in Bassam's voice.
    `context` (the recent conversation) lets 'email me what we discussed' produce a real body."""
    user_msg = f"Instruction: {instruction}\nRecipient: {to_hint}"
    if context:
        user_msg += f"\n\nRecent conversation to draw the content from:\n{context[:1800]}"
    r = anthropic_client.messages.create(
        model=FAST_MODEL, max_tokens=400,
        system=("Write a concise, friendly email as Engineer Bassam (a software engineering student). "
                "If the instruction refers to something discussed, use the conversation context to write "
                "the actual content. Reply with EXACTLY:\nSUBJECT: <subject>\nBODY: <body>\n"
                "No greetings like 'Dear', keep it natural and short. Sign off as 'Bassam'."),
        messages=[{"role": "user", "content": user_msg}]
    )
    txt = r.content[0].text
    subj, body = "(no subject)", txt
    for line in txt.splitlines():
        if line.upper().startswith("SUBJECT:"):
            subj = line.split(":", 1)[1].strip()
        elif line.upper().startswith("BODY:"):
            body = line.split(":", 1)[1].strip()
    # body may continue on following lines
    if "BODY:" in txt:
        body = txt.split("BODY:", 1)[1].strip()
    return subj, body

def _resolve_recipient(user_input, t):
    """Work out who an email is for: explicit address, 'myself'/'me', a reply, or a saved contact."""
    addr = re.search(r"[\w.\-]+@[\w.\-]+\.\w+", user_input)
    if addr:
        return addr.group(0), None
    if "repl" in t and last_email.get("from"):
        return last_email["from"], "Re: " + last_email.get("subject", "")
    # to himself — Jarvis knows Bassam's own Gmail
    if (t.strip() in ("me", "myself") or any(w in t for w in
            ["myself", "to me", " me ", "email myself", "send it to me", "send to me",
             "my own email", "my email", "my gmail", "my inbox", "to my email"])):
        own = os.environ.get("GMAIL_ADDRESS")
        if own:
            return own, None
    for name in memory.get("contacts", {}):
        if name in t:
            return resolve_contact(name), None
    return None, None

def _stage_email(instruction, to, subj_prefix=None):
    """Draft the email (using recent conversation as context) and stage it for an exact-confirm send."""
    last_assistant = next((m["content"] for m in reversed(conversation_history)
                           if m.get("role") == "assistant" and isinstance(m.get("content"), str)), "")
    subj, body = draft_email(instruction, to, last_assistant)
    if subj_prefix:
        subj = subj_prefix
    # Email is irreversible: read the draft back and require an EXACT spoken confirm.
    # The actual send happens in execute_pending() only after "send it".
    pending_email.clear()
    pending_email.update({"to": to, "subject": subj, "body": body})
    pending_action["action"] = "send_email"
    preview = body if len(body) <= 320 else body[:320] + "…"
    return (f"Here's the draft to {to}, subject '{subj}': {preview} "
            f"Say 'send it' to send, or 'cancel', Engineer Bassam.")

def handle_email_send(user_input, t):
    # save a contact: "alice's email is x@y.com" / "save alice email x@y.com"
    m = re.search(r"([a-z]+)('s)?\s+email\s+(is\s+)?([\w.\-]+@[\w.\-]+)", t)
    if m:
        memory.setdefault("contacts", {})[m.group(1).lower()] = m.group(4)
        save_memory(memory)
        return f"Saved {m.group(1).capitalize()}'s email, Engineer Bassam."

    to, subj_prefix = _resolve_recipient(user_input, t)
    if not to:
        # remember the request and ask — the NEXT utterance (an address or "myself") completes it
        pending_action["action"] = "email_recipient"
        pending_action["value"] = user_input
        return "Who should I send it to, Engineer Bassam? Say the email address, or just say 'myself'."

    return _stage_email(user_input, to, subj_prefix)

def stripe_summary():
    key = os.environ.get("STRIPE_API_KEY")
    if not key:
        return "No Stripe key set yet, Engineer Bassam. Add a read-only key and I'll track your sales."
    try:
        from datetime import datetime, time as dtime
        start = int(datetime.combine(datetime.now().date(), dtime.min).timestamp())
        h = {"Authorization": f"Bearer {key}"}
        ch = httpx.get("https://api.stripe.com/v1/charges",
                       params={"created[gte]": start, "limit": 100}, headers=h, timeout=15).json()
        if "error" in ch:
            return f"Stripe error: {ch['error'].get('message','')}"
        paid = [c for c in ch.get("data", []) if c.get("paid") and c.get("status") == "succeeded"]
        total = sum(c["amount"] for c in paid) / 100.0
        cur = (paid[0]["currency"].upper() if paid else "USD")
        bal = httpx.get("https://api.stripe.com/v1/balance", headers=h, timeout=15).json()
        avail = sum(b["amount"] for b in bal.get("available", [])) / 100.0 if "available" in bal else 0
        return (f"Today: {len(paid)} sales totaling {total:.2f} {cur}. "
                f"Available balance {avail:.2f} {cur}, Engineer Bassam.")
    except Exception as e:
        return f"Couldn't reach Stripe: {e}"

def handle_time(t):
    now = datetime.now()
    wants_date = any(w in t for w in ["date", "what day", "day is it", "today", "month", "year"])
    wants_time = any(w in t for w in ["time", "clock", "hour", "o'clock"])
    clock = now.strftime("%I:%M %p").lstrip("0")
    day = now.strftime("%A, %B %d, %Y")
    if wants_date and wants_time:
        return f"It's {clock} on {day}, Engineer Bassam."
    if wants_date:
        return f"Today is {day}, Engineer Bassam."
    return f"It's {clock}, Engineer Bassam."

def system_status():
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=0.5)
        ram = psutil.virtual_memory().percent
        parts = [f"CPU at {cpu:.0f} percent", f"memory at {ram:.0f} percent"]
        bat = psutil.sensors_battery()
        if bat is not None:
            state = "charging" if bat.power_plugged else "on battery"
            parts.append(f"battery {bat.percent:.0f} percent, {state}")
        return "Status, Engineer Bassam: " + ", ".join(parts) + "."
    except Exception as e:
        return f"Couldn't read system status: {e}"

def speak_guarded(text):
    """Speak from a timer thread without the mic hearing it."""
    is_speaking.set()
    try:
        speak(text)
    finally:
        last_spoke_at[0] = time.time()
        time.sleep(0.4)
        is_speaking.clear()

def load_reminders():
    try:
        with open(REMINDERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

def save_reminders(rem):
    try:
        with open(REMINDERS_FILE, "w", encoding="utf-8") as f:
            json.dump(rem, f, indent=2)
    except Exception:
        pass

def add_reminder(due_ts, message):
    rem = load_reminders()
    rem.append({"due": due_ts, "message": message, "fired": False})
    save_reminders(rem)

def pop_due_reminders():
    """Return reminders that are due (incl. overdue) and mark them fired — atomic-ish."""
    rem = load_reminders()
    now = time.time()
    due = [r for r in rem if not r.get("fired") and r.get("due", 0) <= now]
    if due:
        for r in due:
            r["fired"] = True
        save_reminders(rem)
    return due

def pending_reminders():
    return [r for r in load_reminders() if not r.get("fired")]

def _delay_until(hour, minute):
    """Seconds until the next occurrence of hour:minute (rolls to tomorrow if past)."""
    from datetime import datetime, timedelta
    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return int((target - now).total_seconds())

def parse_reminder(t):
    """Parse a reminder/timer phrase. Returns one of:
      ("set", delay_seconds, message)   -> schedule it
      ("ambiguous", hour, minute, msg)  -> need AM/PM from the user
      ("bad", None, None)               -> a time was mentioned but it's invalid
      None                              -> no time phrase found at all
    Past clock-times roll forward to the next day instead of firing immediately."""
    from datetime import datetime, timedelta
    msg = "your reminder"
    mm = re.search(r"\b(?:to|that|about|of)\s+(.*)", t)
    if mm:
        msg = mm.group(1).strip(" .?")
        # strip a trailing time expression so it doesn't leak into the message text
        msg = re.sub(r"\s+(?:at\s+\d.*|in\s+\d+\s*(?:sec|second|min|minute|hour|hr|day).*"
                     r"|tomorrow.*|next day.*)$", "", msg).strip() or "your reminder"
    # relative: in N seconds/minutes/hours/days
    rel = re.search(r"(?:in|for)\s+(\d+)\s*(sec|second|min|minute|hour|hr|day)", t)
    if rel:
        n = int(rel.group(1)); unit = rel.group(2)
        mult = 1 if unit.startswith("sec") else 60 if unit.startswith("min") else 86400 if unit.startswith("day") else 3600
        return ("set", n * mult, msg)
    # absolute: at H[:MM] am/pm
    ab = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", t)
    if ab:
        hour = int(ab.group(1)); minute = int(ab.group(2) or 0)
        ap = (ab.group(3) or "").replace(".", "")
        # validate ranges so a misheard "at 80" doesn't crash the turn
        if hour > 23 or minute > 59 or (ap in ("am", "pm") and hour > 12):
            return ("bad", None, None)
        tomorrow = "tomorrow" in t or "next day" in t
        # bare 1-12 hour with no am/pm is ambiguous -> ask
        if not ap and 1 <= hour <= 12 and not tomorrow:
            return ("ambiguous", hour, minute, msg)
        if ap == "pm" and hour < 12: hour += 12
        if ap == "am" and hour == 12: hour = 0
        now = datetime.now()
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if tomorrow:
            target += timedelta(days=1)
        elif target <= now:               # already passed today -> next day
            target += timedelta(days=1)
        return ("set", int((target - now).total_seconds()), msg)
    # "tomorrow" with no specific time -> tomorrow 9am
    if "tomorrow" in t or "next day" in t:
        now = datetime.now()
        target = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
        return ("set", int((target - now).total_seconds()), msg)
    return None

def schedule_reminder(delay, message):
    due_ts = time.time() + delay
    add_reminder(due_ts, message)
    if delay <= 0:
        return f"That time's already passed, Engineer Bassam — I'll remind you right now: {message}."
    if delay < 60:
        when = f"{int(delay)} seconds"
    elif delay < 3600:
        when = f"{delay // 60} minute" + ("s" if delay // 60 != 1 else "")
    elif delay < 86400:
        h, mnt = int(delay // 3600), int((delay % 3600) // 60)
        when = f"{h} hour" + ("s" if h != 1 else "") + (f" {mnt} minutes" if mnt else "")
    else:
        when = "tomorrow"
    return f"Got it — I'll remind you in {when}, Engineer Bassam."

def time_greeting():
    h = datetime.now().hour
    if h < 12:
        return "Good morning"
    if h < 17:
        return "Good afternoon"
    return "Good evening"

def build_brief_text():
    """A spoken brief: time-based greeting + email that matters + a focus."""
    now = datetime.now()
    greeting = time_greeting()
    date_str = now.strftime("%A, %B %d")
    try:
        emails = get_emails(count=8)
    except Exception as e:
        emails = f"(email unavailable: {e})"
    prompt = (
        f"Start your reply EXACTLY with '{greeting}, Engineer Bassam.' — do not invent a different "
        f"greeting. Then give a SHORT spoken brief (4-6 sentences, no lists, no markdown) for {date_str}: "
        f"surface the 2-3 emails that actually matter (skip junk), then ONE sharp focus tied to his goals "
        f"(better engineer, AI, making money).\n\nUnread email:\n{emails}\n\n{memory_summary()}"
    )
    r = anthropic_client.messages.create(
        model=FAST_MODEL, max_tokens=300,
        messages=[{"role": "user", "content": prompt}]
    )
    return r.content[0].text

def handle_power(t):
    # lock — word boundary so "blockchain"/"o'clock" don't trigger it
    if re.search(r"\block\b", t):
        subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"])
        return "Locked, Engineer Bassam."
    # sleep — require a device word so casual "I need sleep" doesn't suspend the PC
    if "sleep" in t and any(x in t for x in ["pc", "computer", "laptop", "machine", "screen", "mode", "it"]) or "go to sleep" in t:
        subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        return "Going to sleep, Engineer Bassam."
    if "restart" in t or "reboot" in t:
        pending_action["action"] = "restart"
        return "That will restart the PC. Say yes to confirm, Engineer Bassam."
    if any(w in t for w in ["shut down", "shutdown", "turn off", "power off", "turn it off"]):
        pending_action["action"] = "shutdown"
        return "That will shut down the PC. Say yes to confirm, Engineer Bassam."
    if any(w in t for w in ["log off", "log out", "sign out", "log me off", "log me out", "logoff"]):
        pending_action["action"] = "logoff"
        return "That will log you off. Say yes to confirm, Engineer Bassam."
    return None

def execute_pending():
    a, v = pending_action["action"], pending_action["value"]
    pending_action["action"] = None
    try:
        if a == "deliver_brief":
            return build_brief_text()
        if a == "build_plan":
            return build_plan()
        if a == "run_claude":
            try:
                _launch_claude_code(v or "")
                return "On it, Engineer Bassam — Claude's working on it in your terminal now."
            except Exception as e:
                return f"Couldn't launch Claude Code: {e}"
        if a == "send_email":
            try:
                send_email(pending_email["to"], pending_email["subject"], pending_email["body"])
                return f"Sent to {pending_email['to']}, Engineer Bassam."
            except Exception as e:
                return f"Couldn't send: {e}"
        if a == "shutdown": subprocess.Popen(["shutdown", "/s", "/t", "0"]); return "Shutting down. Goodbye, Engineer Bassam."
        if a == "restart": subprocess.Popen(["shutdown", "/r", "/t", "0"]); return "Restarting now, Engineer Bassam."
        if a == "logoff": subprocess.Popen(["shutdown", "/l"]); return "Logging off, Engineer Bassam."
        import pyautogui
        if a == "click": pyautogui.click(); return "Done."
        if a == "type": pyautogui.typewrite(v or "", interval=0.04); return "Typed it."
        if a == "scroll": pyautogui.scroll(4 if "up" in (v or "") else -4); return "Scrolled."
        if a == "hotkey": pyautogui.hotkey(*(v or "").replace("+", " ").split()); return "Done."
    except Exception as e:
        return f"Action failed: {e}"
    return "Couldn't do that."

# ---------- Main loop ----------
def main():
    print("=" * 40)
    print("  JARVIS — Engineer Bassam's AI")
    print("  Always listening. Ctrl+C to quit.")
    print("=" * 40)
    clean_own_memory()   # tidy his own memory every startup
    try:
        import jarvis_consolidate as _consolidate
        threading.Thread(target=_consolidate.maybe_run_background, daemon=True).start()
    except Exception:
        pass
    # A watchdog crash-recovery sets this flag so the restart is SILENT (no greeting) — the
    # infrastructure stays invisible. Intentional starts/reloads still greet.
    silent_boot = os.path.exists(SILENT_BOOT_FLAG)
    # The watchdog writes the silent flag on EVERY launch — including the very first one right
    # after a reboot — which used to swallow the startup greeting entirely. So treat a launch that
    # happens shortly after the machine booted as a genuine FIRST START and greet regardless. Only
    # a mid-session auto-recovery (machine already up a while) stays silent, keeping crash recovery
    # invisible.
    just_booted = False
    try:
        import psutil
        just_booted = (time.time() - psutil.boot_time()) < 240   # within 4 min of system boot
    except Exception:
        just_booted = False
    is_silent = silent_boot and not just_booted
    archive_convo_on_restart(is_silent)   # restart -> fresh convo; only a silent quick recovery keeps it
    try: os.remove(SILENT_BOOT_FLAG)
    except Exception: pass
    service_log("Voice core started" + (" (silent auto-recovery)" if is_silent else ""))
    if not is_silent:
        speak("Jarvis online, Engineer Bassam.")
    announce_selffix()   # if we just restarted after fixing our own code: apologize + report

    text_queue = queue.Queue()
    # is_speaking and last_spoke_at are module-level (shared with timers/reminders)

    recognizer.energy_threshold = 100
    recognizer.dynamic_energy_threshold = False
    # 0.6s cut Bassam off mid-thought. 1.3s lets him pause naturally between words/clauses
    # before Jarvis treats the turn as finished.
    recognizer.pause_threshold = 1.3

    def callback(rec, audio):
        # always respect mutes + the post-unmute grace
        if (mic_muted.is_set() or mic_muted_toggle.is_set()
                or time.time() - mute_released_at[0] < 2.5):
            return
        speaking_now = is_speaking.is_set()
        # when NOT speaking, keep the brief post-speech cooldown to avoid self-echo
        if not speaking_now and time.time() - last_spoke_at[0] < 1.0:
            return
        wav = audio.get_wav_data()
        text = None
        stt_url = "https://api.deepgram.com/v1/listen?model=nova-2&language=en&smart_format=true"
        # Keyword boosting — ON by default (jarvis_disable_smart_stt.flag to turn off).
        # Improves recognition of names/apps (Jarvis, BasKitana, Spotify...).
        if _smart_stt_on():
            try:
                stt_url = _smart.deepgram_url(stt_url)
            except Exception:
                pass
        for attempt in range(2):   # one retry on transient network hiccups
            try:
                resp = httpx.post(
                    stt_url,
                    headers={"Authorization": f"Token {DEEPGRAM_KEY}", "Content-Type": "audio/wav"},
                    content=wav, timeout=20
                )
                text = resp.json()["results"]["channels"][0]["alternatives"][0]["transcript"].strip()
                break
            except (httpx.TimeoutException, httpx.TransportError):
                continue   # transient — silently retry/skip, no scary error
            except Exception as e:
                print(f"[STT error: {e}]")
                return
        if text:
            # while Jarvis is talking, need 2+ words to count as a real barge-in (not echo)
            if speaking_now and len(text.split()) < 2:
                return
            if speaking_now:
                interrupt_event.set()   # cut off Jarvis immediately
                print("[interrupted]")
            last_user_speech_at[0] = time.time()   # mark active speech so proactive prompts hold
            print(f"\nYou: {text}")
            text_queue.put(text)

    def processor():
        while True:
            try:
                text = text_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            interrupt_event.clear()   # fresh turn — clear any prior barge-in flag
            is_speaking.set()
            try:
                result = think_stream(text)
                if isinstance(result, str):
                    speak(result)
                    reply = result
                else:
                    reply = speak_stream(result)
                # auto-save durable facts from every exchange (string + streamed)
                if reply:
                    auto_remember(text, reply)
                convo_log(text, reply or "")   # append to today's working memory
            except Exception as e:
                print(f"[Error: {e}]")
            last_spoke_at[0] = time.time()
            time.sleep(0.4)
            is_speaking.clear()

    # Pick a REAL microphone. Never use Stereo Mix / loopback (that captures
    # speaker output, not your voice). Prefer headset mics, then any real mic.
    names = sr.Microphone.list_microphone_names()
    BAD = ["stereo mix", "sound mapper", "primary sound", "wave", "line in",
           "what u hear", "loopback", "midi", "spdif", "output"]
    def is_real_mic(n):
        nl = n.lower()
        return not any(b in nl for b in BAD)
    def mic_opens(idx):
        try:
            with sr.Microphone(device_index=idx) as s:
                return s.stream is not None
        except Exception:
            return False

    candidates = []
    for kw in ("SteelSeries", "HyperX"):                      # 1. preferred headsets
        candidates += [i for i, n in enumerate(names) if kw in n and "icrophone" in n]
    candidates += [i for i, n in enumerate(names)             # 2. any named microphone
                   if "icrophone" in n and is_real_mic(n) and i not in candidates]
    candidates += [i for i, n in enumerate(names)             # 3. headset (e.g. bluetooth)
                   if "headset" in n.lower() and is_real_mic(n) and i not in candidates]
    candidates += [i for i, n in enumerate(names)             # 4. any other real input
                   if is_real_mic(n) and i not in candidates]

    mic_index = None
    chosen_name = "NONE"
    for c in candidates:
        if mic_opens(c):
            mic_index = c
            chosen_name = names[c]
            break

    if mic_index is None:
        print("[!] No working microphone found — turn on your headset (SteelSeries/HyperX) and relaunch.")
        speak("Engineer Bassam, I can't find a microphone. Turn on your headset and restart me.")
    print(f"[Mic: {chosen_name}]")
    print("[Ready — just talk]")

    # NOTE: The old "proactive screen watcher" (glanced at the screen every ~9 min and spoke up on
    # its own) was REMOVED at Bassam's request — Jarvis only talks when spoken to. The on-demand
    # "what's on my screen" vision path is separate and untouched, as is crash recovery.

    # One-shot brief: 3 minutes after start, ASK first — deliver only if he says yes
    def brief_timer():
        time.sleep(180)  # 3 minutes
        # Only prompt during a genuine pause — never cut Bassam off mid-utterance.
        # Wait until he's been silent for SILENCE_BEFORE_BRIEF and nothing is queued/speaking.
        SILENCE_BEFORE_BRIEF = 2.0   # seconds of no detected speech before it's safe to prompt
        while (is_speaking.is_set() or not text_queue.empty()
               or mic_muted.is_set() or mic_muted_toggle.is_set()
               or time.time() - last_user_speech_at[0] < SILENCE_BEFORE_BRIEF):
            time.sleep(0.5)
        try:
            is_speaking.set()
            pending_action["action"] = "deliver_brief"
            speak("Want your brief, Engineer Bassam?")
        except Exception as e:
            print(f"[Brief error: {e}]")
        finally:
            last_spoke_at[0] = time.time()
            time.sleep(0.4)
            is_speaking.clear()
    threading.Thread(target=brief_timer, daemon=True).start()

    # Hold Ctrl+Win to mute Jarvis (so it ignores Wispr dictation); release to listen
    try:
        import keyboard
        def on_key(_):
            held = keyboard.is_pressed("ctrl") and keyboard.is_pressed("windows")
            if held and not mic_muted.is_set():
                mic_muted.set(); print("[muted — holding Ctrl+Win]")
            elif not held and mic_muted.is_set():
                mic_muted.clear()
                mute_released_at[0] = time.time()   # start grace window
                print("[listening]")
        keyboard.hook(on_key)
        print("[Hold Ctrl+Win = mute while held]")
        # Ctrl+Alt+M = toggle mute on/off
        def toggle_mute_btn():
            if mic_muted_toggle.is_set():
                mic_muted_toggle.clear()
                mute_released_at[0] = time.time()   # grace window
                print("[unmuted — Ctrl+Alt+M]")
                threading.Thread(target=lambda: speak_guarded("Listening, Engineer Bassam."), daemon=True).start()
            else:
                mic_muted_toggle.set(); print("[muted — Ctrl+Alt+M]")
        keyboard.add_hotkey("ctrl+alt+m", toggle_mute_btn)
        print("[Ctrl+Alt+M = toggle mute on/off]")
        # Ctrl+Alt+J = show/hide Jarvis's background terminal (NEVER launches a new copy).
        keyboard.add_hotkey("ctrl+alt+j", lambda: _toggle_console("toggle"))
        print("[Ctrl+Alt+J = show/hide the terminal]")
    except Exception as e:
        print(f"[mute hotkey unavailable: {e}]")

    threading.Thread(target=processor, daemon=True).start()
    stop = None
    if mic_index is not None:
        try:
            stop = recognizer.listen_in_background(sr.Microphone(device_index=mic_index), callback, phrase_time_limit=20)
        except Exception as e:
            print(f"[Mic open failed: {e}]")
    # if nothing worked, keep the process alive so a headset can be plugged in,
    # but don't listen on Stereo Mix (it would hear the speakers, not you)

    try:
        while True:
            time.sleep(0.1)
    except KeyboardInterrupt:
        stop(wait_for_stop=False)
        speak("Goodbye, Engineer Bassam.")
        sys.exit(0)

if __name__ == "__main__":
    import traceback
    while True:
        try:
            main()
            break
        except KeyboardInterrupt:
            break
        except SystemExit:
            break
        except Exception as e:
            # log the crash so it's never invisible, then self-heal
            try:
                with open(str(JARVIS_ROOT / "jarvis_error.log"), "a", encoding="utf-8") as f:
                    f.write(f"\n--- crash {datetime.now()} ---\n{traceback.format_exc()}\n")
            except Exception:
                pass
            print(f"[Jarvis crashed: {e}; restarting in 3s]")
            time.sleep(3)
            # relaunch a FRESH process instead of re-running main() in a dirty one
            # (stale threads/mic handles from the crash would otherwise linger)
            try:
                os.execv(sys.executable, [sys.executable] + sys.argv)
            except Exception:
                pass  # fall back to in-process retry if exec fails
