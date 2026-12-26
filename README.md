# Jarvis

Voice-driven personal AI assistant for Windows — always listening, routes commands to Claude, speaks through Cartesia Sonic, remembers context, controls your PC, email, music, and Telegram.

Built by [Bassam Kitana](https://github.com/BasKitana) as a real daily-driver assistant, not a demo chatbot.

## Local-first roadmap

The next iteration of Jarvis is a planned open-source Windows assistant designed for everyday work. The goal is to talk to it in Arabic, English, or a mix of both, ask about the active window, and have it carry out tasks across apps with your approval for sensitive actions.

- **Voice** supports streaming conversation and lets you interrupt while Jarvis is speaking.
- **Desktop control** uses screenshots and accessibility data to understand your screen, discover apps, and verify actions.
- **Personal memory** retrieves relevant preferences, projects, and corrections across sessions. You can inspect, edit, or delete what Jarvis remembers.
- **Local inference** targets consumer GPUs with roughly 8 GB of VRAM, with CPU fallback where practical. The design requires no webcam or paid AI APIs.

The setup below describes the current release, which uses cloud services for transcription, inference, and speech.

## Features

- **Voice core** — Deepgram STT, Cartesia TTS, barge-in, mic ducking
- **Smart routing** — fast Haiku for chat, Opus/Sonnet for hard work, vision for screen
- **PC control** — open apps, volume, power, files, web search, Spotify, YouTube
- **Email** — read inbox, draft/send (with confirmation), open links from mail
- **Memory** — long-term facts, Obsidian notes, reminders, session summaries
- **Telegram bridge** — text/voice from your phone
- **Self-healing** — watchdog relaunch, crash recovery, optional self-repair via Claude Code

## Requirements

- Windows 10/11
- Python 3.11+ (tested on 3.13)
- Microphone (headset recommended)
- API keys: Anthropic, Cartesia, Deepgram (minimum for voice)
- Optional: Gmail app password, Telegram bot token, Spotify refresh token, Stripe

## Quick start

```powershell
git clone https://github.com/BasKitana/jarvis.git
cd jarvis
python -m pip install -r requirements.txt
```

Set environment variables (Windows **User** environment, or System):

| Variable | Required | Purpose |
|----------|----------|---------|
| `ANTHROPIC_API_KEY` | Yes | Claude brain |
| `CARTESIA_API_KEY` | Yes | Voice output |
| `DEEPGRAM_API_KEY` | Yes | Speech-to-text |
| `TELEGRAM_BOT_TOKEN` | For phone | Telegram bridge |
| `GMAIL_ADDRESS` / `GMAIL_APP_PASSWORD` | For email | Gmail IMAP/SMTP |
| `SPOTIFY_*` | For music | Spotify playback |

See `.env.example` for the full list.

Run:

```powershell
python jarvis.py
```

Or double-click `start_jarvis.bat`.

### Optional: install path

By default Jarvis uses your user home folder (`JARVIS_ROOT`). Override with:

```powershell
setx JARVIS_ROOT "C:\path\to\your\jarvis\folder"
```

Obsidian vault (for notes/memory markdown):

```powershell
setx OBSIDIAN_VAULT "C:\path\to\your\Obsidian\vault"
```

### ffmpeg

Voice depth post-processing needs `ffmpeg` on PATH, or set `FFMPEG_BIN`.

### Watchdog (auto-start on boot)

Schedule `jarvis_watchdog.vbs` in Task Scheduler (run at logon, hidden).

## Hotkeys

| Key | Action |
|-----|--------|
| `Ctrl+Alt+J` | Show/hide terminal or live chat viewer |
| `Ctrl+Alt+M` | Toggle mute |
| `Ctrl+Win` (hold) | Mute while held (Wispr dictation) |

Say **"restart yourself"** to reload code in-place (visible console) or respawn (hidden mode).

## Tests

Offline routing regression (no API keys, no mic):

```powershell
python jarvis_qa\eval_harness.py
```

## Project layout

| File | Role |
|------|------|
| `jarvis.py` | Main voice assistant |
| `jarvis_smart.py` | Model routing, memory ranking, tool-use layer |
| `jarvis_telegram.py` | Telegram bridge |
| `jarvis_console.py` | Terminal show/hide |
| `jarvis_qa/` | Offline eval harness |

Full command reference: [JARVIS.md](JARVIS.md)

## Security

This repo is the **source code only**. Your memory files, chat logs, API keys, and Obsidian notes stay on your machine and are listed in `.gitignore`. Review before publishing any fork with your own data.

## License

MIT — see [LICENSE](LICENSE).
