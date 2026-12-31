# Agent Setup & Runtime Instructions (`Muse` / AI Worker)
# دستور کار نصب خودکار و اجرای ایجنت پردازش‌کننده اینباکس

This guide tells **Muse** (or any AI agent) how to **automatically install, configure, start, and operate** this Telegram bot when a user hands over the repository folder or downloaded ZIP file.

---

## Part 1: Auto-Install & First-Time Setup (When User Gives You the ZIP)

If the user gives you this repository (or its downloaded `.zip` archive) and asks you to set it up and run it, execute these exact steps:

1. **Extract & Verify Workspace:**
   - If given a `.zip`, unzip it into a clean working directory (e.g., `muse-assistant-bot/`).
   - Verify `python3 --version` is **3.10+**. (Core bot uses Python stdlib only — no `pip install` needed unless the user asks for local `faster-whisper` transcription.)
2. **Create `config.json`:**
   - If `config.json` does not exist, copy `config.example.json` to `config.json`.
3. **Collect Required Credentials Securely (Ask the User Once):**
   - `admin_telegram_id` (required numeric Telegram user ID — the bot will NOT work without it) → write into `config.json`.
   - `TELEGRAM_BOT_TOKEN` (required from `@BotFather`) → store **only** as an environment variable (never inside `config.json`, code, or git).
   - `GEMINI_API_KEY` (optional, for voice replies) → store **only** as an environment variable.
   - Optional: `assistant_name`, `bot_username`, `instagram_username`, `miniapp_url` in `config.json`.
4. **Launch Bot & Watchdog:**
   - Export `TELEGRAM_BOT_TOKEN` (and `GEMINI_API_KEY` if provided).
   - Start the bot in background: `nohup python3 bot/bot.py >> data/bot.log 2>&1 &`
   - Make `watchdog/watchdog.sh` executable (`chmod +x watchdog/watchdog.sh`) and schedule it via cron/systemd or run `WATCHDOG_LOOP=1 ./watchdog/watchdog.sh`.
5. **Confirm Live Connection:**
   - Send a quick confirmation message to the admin via:
     `python3 bot/telegram.py send-message --chat-id <admin_telegram_id> --text 'ربات با موفقیت راه‌اندازی و به Muse متصل شد ✅'`

---

## Part 2: Runtime Inbox Processing Loop (دستور کار اجرایی ایجنت)

این ربات کارهای واقعی را در `data/inbox.jsonl` صف می‌کند. ایجنت شما (Muse یا هر ورکر دیگری) باید:

1. هر خط JSON موجود در `data/inbox.jsonl` را به ترتیب بخواند و کار خواسته‌شده را واقعاً انجام دهد.
2. جواب را در همان تلگرام بفرستد:
   - متن: `python3 bot/telegram.py send-message --chat-id <chat_id> --text '...'`
   - ویس: `send-voice` | عکس: `send-photo` | ویدیو: `send-video`
3. پیام متنی جواب متنی بگیرد؛ پیام صوتی (ویس) جواب صوتی با Gemini TTS بگیرد:
   `python3 gemini/tts.py --text '...' --out /tmp/reply.ogg`
   (اگر `GEMINI_API_KEY` تنظیم نشده باشد، متنی جواب دهد و اطلاع دهد که پاسخ صوتی هنوز فعال نیست.)
4. اگر خط اینباکس دارای `progress_message_id` است، همان پیام پیشرفت را در مراحل واقعی کار ویرایش کند:
   `python3 bot/telegram.py progress-update --chat-id <id> --message-id <mid> --title '<title>' --pct 25|50|75|90|100 --note '<مرحله فعلی>'`
5. فقط **پس از ارسال موفق جواب**، آن خط را از `data/inbox.jsonl` به `data/done.jsonl` منتقل کند.
6. هرگز توکن، کلید API یا رمز عبور را در تلگرام نخواهد یا چاپ نکند. خرید، پرداخت و تأییدهای امنیتی همیشه بیرون از تلگرام می‌مانند.
7. زمان‌بندی‌ها را به‌عنوان تسک واقعی در سیستم زمان‌بندی ایجنت ثبت کند، نه فقط داخل یک فایل متنی.

نگهبان (`watchdog/watchdog.sh`) ربات را زنده نگه می‌دارد؛ بیدار کردن ایجنت برای اینباکس جدید با خود ایجنت است (مثلاً هوک/کرون هر ۵ ثانیه که تغییر اندازه `data/inbox.jsonl` را چک کند).
