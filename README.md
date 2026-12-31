# Muse Assistant Bot (`muse-assistant-bot`)

🌐 Language: **English** | [فارسی (Persian)](README.fa.md)

A Persian, admin-only Telegram assistant bot built with **Python standard library only** — turning Telegram into a remote control panel and chat workspace for **Muse** (or any AI agent) when you don't have access to the desktop or web app.

![Release](https://img.shields.io/badge/Release-v1.0.0-d4af37)
![Python](https://img.shields.io/badge/Python-%3E%3D3.10-3c873a)
![Dependencies](https://img.shields.io/badge/Core-Stdlib%20Only-d4af37)
![License](https://img.shields.io/badge/License-MIT-d4af37)
![Agent](https://img.shields.io/badge/AI%20Agent-Muse%20Ready-3c873a)

![Muse Assistant Bot Banner](assets/social-preview.png)

> **Security & Architecture Note:** No bot tokens, API keys, or Telegram IDs are included in this repository. All secrets are read exclusively from environment variables (`TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY`), and `config.json`, `.env`, and `data/` are excluded via `.gitignore`. This bot is a **remote interface and task queue** — simple menus and status commands respond instantly, while real AI tasks are queued in `data/inbox.jsonl` for your AI agent (such as Muse) to execute and reply back in Telegram.

## Simple 3-Step Setup with Muse (No Coding Needed)

1. **Download as ZIP:** Click the green **`Code`** button at the top of this page and choose **`Download ZIP`**.
2. **Send the ZIP to Muse:** Upload the downloaded ZIP file directly to **Muse** and tell Muse to install and run it for you.
3. **Enter Your 3 Required Credentials in Muse's Admin Box:** Give Muse (and make sure you enter them in **Muse's admin/credentials box**):
   - **Telegram Bot Token** (`TELEGRAM_BOT_TOKEN` from `@BotFather`)
   - **Your Numeric Telegram Admin ID** (`admin_telegram_id` — required; the bot will not work without it)
   - **Gemini API Key** (`GEMINI_API_KEY` — for voice replies)

Ready-to-paste prompt for **Muse**:
```text
Extract this ZIP (muse-assistant-bot), read agent/AGENT_INSTRUCTIONS.md, and install & run the Telegram bot for me. Ask me for my TELEGRAM_BOT_TOKEN, numeric admin_telegram_id, and GEMINI_API_KEY (or read them from the admin fields), configure config.json and environment variables, start bot/bot.py and watchdog/watchdog.sh, and monitor data/inbox.jsonl.
```

## Key Capabilities

### 1. Strict Single-Admin Access Control
- **Admin-Only Lock:** Only the numeric `admin_telegram_id` configured in `config.json` can operate the bot.
- **Unauthorized Alerts:** Messages from any other Telegram user are rejected immediately and forwarded to the admin.

### 2. Dual Synchronized Menu System & Mini App
- **7 Categorized Menus:** Instagram, Chat & Tasks, Content Creation, Gemini, Tools, Settings, and Backup & Help — available as both inline buttons and a hideable bottom keyboard (`/menu`, `/hide`).
- **Telegram Mini App:** Includes a ready-to-host WebApp (`miniapp/index.html`) mirroring all 7 categories inside Telegram.

### 3. AI Agent Inbox Queue & Live Progress
- **JSONL Task Queue:** Complex tasks (chat, research, content generation, media analysis, social media workflows) are appended as structured JSON lines to `data/inbox.jsonl`.
- **Live Progress Messages:** Each queued task sends a live status message updated in place at real milestones (`25% / 50% / 75% / 90% / 100%`) with an elapsed-time heartbeat.
- **Safe Human-in-the-Loop Approvals:** Supports inline Approve/Reject buttons for content; payments, purchases, and sensitive security confirmations are never performed inside Telegram.

### 4. Voice Input & Gemini Audio Replies
- **Gemini TTS & Gemini Live:** Voice messages receive natural spoken replies via `gemini/tts.py` or `gemini/live.py` with automatic fallback rules.
- **Optional Local Transcription:** Supports local voice-to-text transcription using `faster-whisper` (`bot/transcribe.py`).

### 5. Social Media & Content Creator Workflows
- **Instagram Management:** Page status, pinned comment checks, comment analysis, 24h story reviews, threaded comment-reply approval queues, content calendar, view-drop alerts, DM/ad checks, competitor tracking, and weekly reports.
- **Content & Subtitles:** Translation, summarization, captions/hashtags, scripts, hooks, covers, voiceover text, and multi-style Persian video subtitles.

### 6. Validated Backup, Restore & Watchdog
- **Safe Backup/Restore:** Code or full backups with strict ZIP validation (whitelisted files only, automatic rejection of tokens/secrets, size limits, and Python syntax checks before writing).
- **Auto-Restart Watchdog:** `watchdog/watchdog.sh` automatically restarts the bot if it disconnects and reports pending items in `data/inbox.jsonl`.
- **Resilient Polling:** Fast 5-second reconnect loop with a single-instance lock to prevent duplicate bot processes.

## Manual Installation & Quick Start

### Prerequisites
- Python **3.10+** (core bot requires zero external packages)
- A Telegram Bot Token from `@BotFather` and your numeric Telegram user ID
- *(Optional)* `GEMINI_API_KEY` for voice replies
- *(Optional)* `faster-whisper`, `numpy`, and `ffmpeg` for local voice transcription

### 1. Clone or Extract the Repository
```bash
git clone https://github.com/ho3ein-yazdan/muse-assistant-bot.git
cd muse-assistant-bot
```

### 2. Configure `config.json` & Environment Variables
```bash
cp config.example.json config.json
# Edit config.json and set your numeric "admin_telegram_id" and "assistant_name"

export TELEGRAM_BOT_TOKEN="your-telegram-bot-token"
export GEMINI_API_KEY="your-gemini-api-key"   # Optional, for voice replies
```

> Never commit `config.json`, `.env`, or `data/` to Git. If a token is ever exposed, revoke it immediately in `@BotFather`.

### 3. Run the Bot & Watchdog
```bash
# Start the core bot
python3 bot/bot.py

# Optional: run the watchdog loop in the background
WATCHDOG_LOOP=1 ./watchdog/watchdog.sh

# Or schedule the watchdog every minute via cron:
# * * * * * /path/to/muse-assistant-bot/watchdog/watchdog.sh >> /path/to/data/watchdog.log 2>&1
```

### 4. Connect Muse or Your AI Agent
Follow [`agent/AGENT_INSTRUCTIONS.md`](agent/AGENT_INSTRUCTIONS.md) so your agent monitors `data/inbox.jsonl`, updates live progress via `bot/telegram.py progress-update`, replies via `bot/telegram.py send-message` / `send-voice`, and archives completed jobs to `data/done.jsonl`.

### 5. Optional Extras
```bash
# Optional local voice transcription
pip install faster-whisper numpy

# Optional Telegram Mini App
# Host miniapp/index.html over HTTPS and paste the URL into "miniapp_url" in config.json
```

## Project Structure

```text
muse-assistant-bot/
├── README.md                    # English documentation
├── README.fa.md                 # Persian documentation (راهنمای فارسی)
├── LICENSE                      # MIT License
├── .gitignore                   # Excludes .env, config.json, data/, logs, backups
├── .env.example                 # Environment variable template (tokens & keys)
├── config.example.json          # Config template (admin_telegram_id, models, Mini App)
├── requirements-optional.txt    # Optional dependencies for local transcription
├── bot/
│   ├── bot.py                   # Core bot (polling, menus, inbox queue, backup/restore, progress)
│   ├── telegram.py              # CLI helper to send text/voice/photo/video & progress updates
│   ├── msgstyle.py              # Dynamic message templates and emoji styles
│   └── transcribe.py            # Optional faster-whisper local voice transcription
├── gemini/
│   ├── tts.py                   # Gemini TTS audio reply generator
│   └── live.py                  # Gemini Live voice-to-voice client
├── miniapp/
│   └── index.html               # Telegram WebApp Mini App UI
├── watchdog/
│   └── watchdog.sh              # Auto-restart watchdog & inbox monitor
├── agent/
│   └── AGENT_INSTRUCTIONS.md    # Auto-setup & runtime protocol for Muse / AI agents
└── data/
    └── .gitkeep                 # Runtime data directory (inbox/done/state — gitignored)
```

## License

This project is licensed under the [MIT License](LICENSE).
