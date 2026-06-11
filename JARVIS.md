# JARVIS — Engineer Bassam's Personal AI Operating System

Not a chatbot — a voice-driven AI chief of staff, engineer, researcher, and operator.
Always-listening, sees both screens, runs the PC, manages email, plays music, searches the
web, remembers you over time, routes to the strongest model for hard work, and reaches you
on your phone. Built one command at a time, June 2026.

---

## Identity / role

Jarvis thinks like a Founder, Product Manager, Software Engineer, Research Analyst, Operations
Manager, and Executive Assistant at once. Goal: help Engineer Bassam *accomplish objectives*,
not just answer questions — reduce the distance between an idea and a finished result.

Principles: **Ownership** (execute, don't just explain) · **Accuracy** (never fake an action) ·
**Autonomy** (when told to do something — save, send, delete, email, build — he just does it and
reports; the only thing he confirms is shutting down/restarting the PC).

---

## Files

| File | Purpose |
|------|---------|
| `jarvis.py` | The voice assistant — brain, model routing, all command handlers |
| `jarvis_telegram.py` | Telegram bridge (text only) + reminder delivery + battery alerts |
| `spotify_auth.py` | One-time Spotify authorization |
| `jarvis_memory.json` | Structured long-term memory (backup) |
| `jarvis_reminders.json` | Persistent reminders (survive restarts) |
| `jarvis_chat.json` | Remembered Telegram chat id |
| `jarvis_error.log` | Crash log (self-healing) |
| Obsidian `KITANA\Jarvis Notes\About Bassam.md` | Jarvis's own growing memory of you |
| Obsidian `KITANA\Random Ideas\` | Your voice-captured notes |
| Obsidian `KITANA\Business Plans\` | Generated implementation plans |

---

## Model routing (automatic, seamless)

- **Chat / casual / planning** → Haiku (fast, cheap)
- **Engineering / research / business / building** → Opus 4.8, falling back to Sonnet 4.6
- **Screen reading** → Sonnet (vision)

You just state the objective; Jarvis picks the model internally. Fast in conversation, elite in execution.

---

## Launch & hotkeys

- `Ctrl+Alt+J` — show/hide Jarvis's hidden terminal (does NOT launch a new instance). If the hidden console can't be revealed, it opens a live **chat viewer** window (`jarvis_chat_viewer.py`) that mirrors today's conversation, so you can always see the chat · the watchdog auto-starts the voice app + bridge on boot, both self-healing
- `Ctrl+Win` (hold) — mute while held (for Wispr dictation), 2.5s grace on release
- `Ctrl+Alt+M` — toggle mute on/off
- "reload yourself" — relaunches with the latest code

---

## Voice commands

**Conversation / knowledge / research**
- General chat · "what's the latest on X" / "research Y" (live web search) · "what time/date is it"

**Business ideas**
- "here's a business idea: ___" → full analysis (problem, customer, revenue, difficulty, risks,
  competition, time to build, MVP, score /10) → offers to build a plan → saves PRD/architecture/
  database/roadmap/go-to-market to Obsidian → offers to start building

**Screen (sees automatically — no need to ask)**
- "what's on my screen", "help me here", "what's this", "is this a scam", "what should I click"

**Email**
- "check my email" · "read my latest email" · "open the interview" (finds + opens the link)
- "email ___ that ___" / "reply to that" (drafts → confirm → send) · "[name]'s email is ___"

**Music / media** — "play Jimmy Cooks by Drake", "play my liked songs", "play music",
"pause", "next song", "play X on YouTube", "search YouTube for Y"

**Open / close / files** — "open YouTube / Spotify / VS Code" (fuzzy: "versus code" works),
"open my resume", "close Chrome / this tab / this window"

**PC control** — type, press enter, copy/paste, undo, save, new tab, full screen, scroll, click,
"minimize / maximize / switch window", volume up/down/set %, "lock / restart / shut down" (confirm)

**Productivity**
- "remind me at 7pm to ___" / "remind me tomorrow" / "in 30 minutes" — persistent, late-delivered to phone
- "what are my reminders" · "take a note that ___" (→ Random Ideas) · "remember ___" (→ Jarvis's memory)
- "any sales today" (Stripe)

**Hand to Claude Code** — "hand this to Claude — build X", "tell Claude to fix the login bug" →
Jarvis sharpens the request into an engineering prompt and launches Claude Code (bypass-permissions)
in your `Documents\Coding` folder to do the work autonomously. Jarvis is the operator; Claude is his coder.

**Control** — "shut up" / "be quiet" (stops instantly, stays silent) · interrupt him anytime by talking ·
"reload yourself" to load latest code

---

## Phone (Telegram — @JARVIS_forkitanabot)

Text only (no voice notes). Everything above + "screenshot" (both monitors), "system status",
"/brief". Reminders are delivered here, even hours late or after a restart.

---

## Memory — Jarvis learns about you

Jarvis saves durable facts about Bassam to `Jarvis Notes\About Bassam.md` in Obsidian and reads
them back on startup — so he remembers you across sessions without re-deriving (no wasted tokens).
"remember ___" stores cleanly; junk/meta is filtered out.

---

## Background

- **Brief** — 3 min after launch, Jarvis ASKS "want your brief?"; on yes, gives a time-based
  greeting + the emails that matter + one focus
- **Proactive** — ~every 9 min glances at the screen and speaks up only if genuinely useful
- **Self-healing** — both processes auto-restart on crash; crashes logged

---

## Tech stack

Deepgram (STT) · Claude Haiku/Sonnet/Opus (routed) · Cartesia Sonic "Henrik" (TTS + Jarvis depth tuning, name said "Baa-ssahm")
· pygame · pycaw (volume) · pyautogui (control) · ddgs (web) · Gmail IMAP/SMTP · Spotify Web API ·
Stripe (read-only) · Telegram Bot API. Keys stored in Windows User registry, loaded on launch.

---

## Autonomy

Jarvis acts without asking permission — tell him to save, send, delete, email, open, or build and
he does it, then reports. The ONLY confirmation left is shutting down / restarting the PC.

## Heavy engineering → Claude Code

The voice Jarvis is the chief-of-staff / analyst / operator and routes hard thinking to Opus. For
deep autonomous multi-file coding, he hands the task to **Claude Code** ("hand this to Claude...") —
which opens in your project folder and does the engineering. Operator (Jarvis) + coder (Claude).

## Maintenance, tests & dependencies

- `requirements.txt` — pinned-floor list of all third-party deps. Reinstall with
  `python -m pip install -r requirements.txt`. (ffmpeg is external, not pip.)
- `jarvis_maintenance.py` — data hygiene tool. Dedupes + de-junks `jarvis_memory.json`
  and `jarvis_updates.json`, writing a timestamped `.bak` before any change.
  Run `python jarvis_maintenance.py --dry-run` to preview, or without the flag to clean.
- `jarvis_qa\test_routing.py` — deterministic, OFFLINE routing regression test (uses the
  oracle harness; no mic/network/API). Run `python jarvis_qa\test_routing.py`.
- `test_jarvis.py` — live integration check (imports, API reachability, mic, ffmpeg).
  Requires real keys + hardware; not for CI.
- `jarvis_qa\eval_harness.py` — the scored eval suite (routing + model-routing + memory
  ranking). Run `python jarvis_qa\eval_harness.py` (add `-v` for every case). Fails if the
  pass-rate drops below 90% — add a case whenever you fix a bug so regressions can't sneak in.

## The "smarter brain" layer (`jarvis_smart.py`)

Optional add-on module. `jarvis.py` imports it defensively, so if it's missing or errors,
Jarvis behaves exactly as before. Two upgrades are **live** (each falls back automatically):

- **Smarter model routing** — picks the strong model for genuinely hard requests even when
  they're phrased without a hardcoded cue (e.g. "why does my regex keep failing").
- **Relevance-ranked memory** — surfaces the facts that matter to what Bassam just said
  instead of only the most recent ones.

Two heavier upgrades are **ON by default** when `jarvis_smart.py` is present (create a
DISABLE flag to turn off):

- Tool-use (function-calling) fallback — `jarvis_disable_smart_tools.flag` turns it off.
  Lets the model decide and chain actions for novel/compound requests; triaged so pure chat
  stays fast; any failure falls back to normal chat.
- Deepgram keyword boosting — `jarvis_disable_smart_stt.flag` turns it off.

**Voice:** Cartesia Sonic (Blake). `CARTESIA_VOICE_DEPTH` in `jarvis.py` deepens the voice
(speed + pitch shift via ffmpeg). Set `CARTESIA_API_KEY` in Windows User environment
(same place as your other Jarvis keys). If Cartesia fails, Jarvis falls back to the Windows
backup voice automatically.

**Daily consolidation:** `jarvis_consolidate.py` runs once per day at startup (background)
to extract durable facts from the day's conversation into `jarvis_memory.json`. Manual run:
`python jarvis_consolidate.py` or `python jarvis_consolidate.py --force`.

*Built with Claude. One command at a time.*
