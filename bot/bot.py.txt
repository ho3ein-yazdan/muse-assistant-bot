#!/usr/bin/env python3
"""Telegram assistant bot — WhatsApp-like Muse environment inside Telegram.

Design (redesigned 2026-12-28):
- Admin-only (admin_telegram_id in config.json). Non-admin messages are refused and forwarded.
- Simple commands/buttons answer instantly in the bot.
- Everything real (chat, tasks, voice, media, social, reports, profile)
  is queued as structured JSON lines to data/inbox.jsonl;
  the 5-second hook wakes the Muse agent, which does the work and replies
  here in Telegram. Text gets text, voice gets voice (Gemini TTS ONLY —
  user rule 2026-12-28: never Piper or any other voice, even as fallback;
  if Gemini fails, tell the user in Telegram and retry later).
- Content approvals use inline ✅/❌ buttons. Secure Muse approvals and
  payments never happen in Telegram.
- Backup/restore with strict zip validation (whitelist only, no tokens).
- The bot token comes only from the TELEGRAM_BOT_TOKEN env var.
"""

import fcntl
import os
import random
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msgstyle as ms
import glob
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from datetime import datetime


HOST = "api.telegram.org"
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.environ.get("BOT_CONFIG") or os.path.join(REPO_DIR, "config.json")
def _config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

ADMIN_ID = int(_config().get("admin_telegram_id") or 0)
INSTAGRAM_USERNAME = (_config().get("instagram_username") or "").strip()
ASSISTANT_NAME = (_config().get("assistant_name") or "دستیار").strip()
BASE_DIR = os.path.expanduser("data")
STATE_PATH = os.path.join(BASE_DIR, "state.json")
INBOX_PATH = os.path.join(BASE_DIR, "inbox.jsonl")
PENDING_PATH = os.path.join(BASE_DIR, "pending.json")
BACKUP_DIR = os.path.join(BASE_DIR, "backups")
CONNECTOR_DIR = os.path.expanduser(
    ".")

def _miniapp_url():
    try:
        with open(CONFIG_PATH) as f:
            return (json.load(f).get("miniapp_url") or "").strip()
    except Exception:
        return ""

# ---------------------------------------------------------------- keyboards
# Main menu is INLINE (attached to one message, scrolls away, closable),
# NOT a reply keyboard: the old 8-row persistent reply keyboard took half
# the screen, could not be hidden, and every bot reply re-opened it.
MENU_LABELS = {
    "chat": f"💬 چت با {ASSISTANT_NAME}", "new_task": "📝 کار جدید",
    "miniapp": f"🚀 مینی‌اپ {ASSISTANT_NAME}", "image": "🎨 ساخت عکس", "video": "🎬 ساخت ویدیو",
    "social": "📱 شبکه‌های اجتماعی", "reports": "📊 گزارش‌ها",
    "pending": "⏳ منتظر تأیید", "profile": "👤 پروفایل و سهمیه",
    "backup": "🗄 بکاپ", "status": "⚙️ وضعیت اتصال", "help": "📜 راهنما",
    "tasks": "📋 کارهای من", "remind": "⏰ یادآوری و زمان‌بندی",
    "search": "🔎 جستجو و تحقیق", "tools": "🧰 ابزارها",
    "files": "🗂 فایل‌ها و حافظه", "settings": "🎛 تنظیمات",
    "ai_settings": "🤖 تنظیمات هوش مصنوعی",
    "page_status": "📈 وضعیت پیج",
    "pin_now": "📌 کامنت پین ویدیوی جدید",
    "comments_analysis": "💬 تحلیل کامنت‌های جدید",
    "stories_24h": "⭕ استوری‌های ۲۴ ساعت گذشته",
    "comment_queue": "✅ صف تأیید پاسخ کامنت‌ها",
    "content_calendar": "🗓 تقویم محتوا و پرونده بعدی",
    "view_alert": "📉 هشدار افت بازدید",
    "daily_story": "🎨 استوری آماده روزانه",
    "dm_check": "📩 بررسی دایرکت و تبلیغات",
    "competitor": "👀 رصد پیج‌های مشابه",
    "weekly_report": "📊 گزارش هفتگی پیج",
}
def _menu_btn(key):
    if key == "miniapp" and _miniapp_url():
        return {"text": MENU_LABELS[key], "web_app": {"url": _miniapp_url()}}
    return {"text": MENU_LABELS[key], "callback_data": f"menu:{key}"}
# Six top-level categories (the owner 2026-12-29): fewer buttons, grouped.
CATEGORIES = {
    "cat_madar": ("📸 اینستاگرام",
                  ["page_status", "pin_now", "comments_analysis",
                   "stories_24h", "comment_queue", "content_calendar",
                   "view_alert", "daily_story", "dm_check", "competitor",
                   "weekly_report", "social", "reports"]),
    "cat_chat": ("💬 چت و کارها",
                 ["chat", "new_task", "tasks", "pending"]),
    "cat_create": ("🎨 ساخت محتوا",
                   ["image", "video", "miniapp"]),
    "cat_gemini": ("✨ جمنای", []),
    "cat_tools": ("🧰 ابزارها",
                  ["search", "files", "remind"]),
    "cat_settings": ("⚙️ تنظیمات",
                     ["ai_settings", "status", "profile"]),
    "cat_backup": ("🗄 بکاپ و راهنما",
                   ["backup", "help"]),
}
CATEGORY_LABELS = {v[0]: k for k, v in CATEGORIES.items()}

def category_keyboard(cat_key):
    rows, row = [], []
    for key in CATEGORIES[cat_key][1]:
        row.append(_menu_btn(key))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if cat_key == "cat_tools":
        rows += [
            [{"text": "🌍 ترجمه", "callback_data": "prompt:translate"},
             {"text": "✂️ خلاصه‌سازی", "callback_data": "prompt:summarize"}],
            [{"text": "✍️ نوشتن متن", "callback_data": "prompt:writing"},
             {"text": "💡 ایده‌پردازی", "callback_data": "prompt:ideas"}],
            [{"text": "🏷 کپشن و هشتگ", "callback_data": "prompt:caption"},
             {"text": "🗺 برنامه‌ریزی", "callback_data": "prompt:planning"}],
            [{"text": "🎬 سناریوی ویدیو", "callback_data": "prompt:script"},
             {"text": "🪝 قلاب ویدیو", "callback_data": "prompt:hook"}],
            [{"text": "📌 عنوان و کاور", "callback_data": "prompt:title_cover"},
             {"text": "🎙 متن گویندگی", "callback_data": "prompt:voice_text"}],
            [{"text": "💬 زیرنویس ویدیو", "callback_data": "prompt:subtitle"}],
        ]
    if cat_key == "cat_gemini":
        rows += [
            [{"text": "💬 کار در چت جمنای", "callback_data": "prompt:gemini_chat"},
             {"text": "🍌 عکس با نانوبنانا", "callback_data": "prompt:gemini_image"}],
            [{"text": "🎥 ویدیو با اومنی", "callback_data": "prompt:gemini_video"},
             {"text": "🎧 داستان و ویس طولانی", "callback_data": "prompt:gemini_story"}],
            [{"text": "🔬 تحقیق عمیق جمنای", "callback_data": "prompt:gemini_research"},
             {"text": "🧪 گوگل AI استودیو", "callback_data": "prompt:gemini_studio"}],
        ]
    rows.append([{"text": "🔙 منوی اصلی", "callback_data": "menu_root"}])
    return {"inline_keyboard": rows}

KEYBOARD = {"inline_keyboard": [
    [{"text": CATEGORIES["cat_madar"][0], "callback_data": "cat:cat_madar"},
     {"text": CATEGORIES["cat_chat"][0], "callback_data": "cat:cat_chat"}],
    [{"text": CATEGORIES["cat_create"][0], "callback_data": "cat:cat_create"},
     {"text": CATEGORIES["cat_gemini"][0], "callback_data": "cat:cat_gemini"}],
    [{"text": CATEGORIES["cat_tools"][0], "callback_data": "cat:cat_tools"},
     {"text": CATEGORIES["cat_settings"][0],
      "callback_data": "cat:cat_settings"}],
    [{"text": CATEGORIES["cat_backup"][0], "callback_data": "cat:cat_backup"}],
    [{"text": "🔽 بستن منو", "callback_data": "menu_close"}],
]}
# Removes the old persistent reply keyboard from the client.
REMOVE_KEYBOARD = {"remove_keyboard": True}

def reply_keyboard():
    """Bottom reply keyboard (the owner 2026-12-29): same buttons under the
    message box, scrollable, hideable via the last row or /hide."""
    def b(key):
        if key == "miniapp" and _miniapp_url():
            return {"text": MENU_LABELS[key], "web_app": {"url": _miniapp_url()}}
        return {"text": MENU_LABELS[key]}
    return {"keyboard": [
        [{"text": CATEGORIES["cat_madar"][0]},
         {"text": CATEGORIES["cat_chat"][0]}],
        [{"text": CATEGORIES["cat_create"][0]},
         {"text": CATEGORIES["cat_gemini"][0]}],
        [{"text": CATEGORIES["cat_tools"][0]},
         {"text": CATEGORIES["cat_settings"][0]}],
        [{"text": CATEGORIES["cat_backup"][0]}],
        [{"text": "🔽 مخفی کردن دکمه‌ها"}],
    ], "resize_keyboard": True, "is_persistent": False,
        "input_field_placeholder": "پیامت رو بنویس یا دکمه‌ای رو بزن…"}

BACKUP_KEYBOARD = {"inline_keyboard": [
    [{"text": "💾 بکاپ کد ربات", "callback_data": "backup_code"},
     {"text": "🗄 پشتیبان کامل", "callback_data": "backup_full"}],
    [{"text": "♻️ بازگردانی از لیست", "callback_data": "restore_list"}],
    [{"text": "📤 بازگردانی از فایل زیپ ارسالی", "callback_data": "restore_upload"}],
]}

SOCIAL_KEYBOARD = {"inline_keyboard": [
    [{"text": "📸 اینستاگرام", "callback_data": "social_menu:instagram"},
     {"text": "👍 فیسبوک", "callback_data": "social_menu:facebook"}],
    [{"text": "⏳ تأییدهای در انتظار", "callback_data": "social:all:pending_approvals"}],
]}

PLATFORM_NAMES = {"instagram": "اینستاگرام", "facebook": "فیسبوک",
                  "all": "شبکه‌های اجتماعی"}
SOCIAL_ACTIONS = [
    ("status", "🔌 وضعیت اتصال/ورود"),
    ("recent_posts", "🗂 پست‌های اخیر"),
    ("new_comments", "💬 کامنت‌های جدید"),
    ("publish_post", "📝 انتشار پست"),
    ("schedule_post", "🗓 زمان‌بندی پست"),
    ("story", "⭕ استوری"),
    ("reply_comments", "↩️ پاسخ به کامنت‌ها"),
    ("performance", "📈 گزارش عملکرد"),
    ("pending_approvals", "⏳ تأییدهای در انتظار"),
]
SOCIAL_ACTION_NAMES = dict(SOCIAL_ACTIONS)

REPORTS_KEYBOARD = {"inline_keyboard": [
    [{"text": "📄 آخرین گزارش", "callback_data": "reports:latest"}],
    [{"text": "🗓 گزارش تسک‌های زمان‌بندی‌شده", "callback_data": "reports:scheduled"}],
    [{"text": "📱 گزارش شبکه‌های اجتماعی", "callback_data": "reports:social"}],
]}
REPORT_LABELS = {"latest": "آخرین گزارش",
                 "scheduled": "گزارش تسک‌های زمان‌بندی‌شده",
                 "social": "گزارش شبکه‌های اجتماعی"}

TASKS_KEYBOARD = {"inline_keyboard": [
    [{"text": "▶️ کارهای فعال", "callback_data": "action:tasks:active"}],
    [{"text": "🗓 کارهای زمان‌بندی‌شده", "callback_data": "action:tasks:scheduled"}],
    [{"text": "🕘 تاریخچه کارها", "callback_data": "action:tasks:history"}],
    [{"text": "⏳ تأییدهای در انتظار", "callback_data": "action:tasks:approvals"}],
]}
REMIND_KEYBOARD = {"inline_keyboard": [
    [{"text": "➕ یادآوری جدید", "callback_data": "prompt:reminder"}],
    [{"text": "🗓 زمان‌بندی کار جدید", "callback_data": "prompt:schedule"}],
    [{"text": "📋 لیست یادآوری‌ها و زمان‌بندی‌ها", "callback_data": "action:reminders:list"}],
]}
SEARCH_KEYBOARD = {"inline_keyboard": [
    [{"text": "🌐 جستجوی وب", "callback_data": "prompt:web_search"},
     {"text": "🔬 تحقیق عمیق", "callback_data": "prompt:research"}],
    [{"text": "📰 اخبار", "callback_data": "prompt:news"},
     {"text": "🌦 آب‌وهوا", "callback_data": "prompt:weather"}],
    [{"text": "💰 قیمت و خرید", "callback_data": "prompt:shopping"}],
]}
TOOLS_KEYBOARD = {"inline_keyboard": [
    [{"text": "🌍 ترجمه", "callback_data": "prompt:translate"},
     {"text": "✂️ خلاصه‌سازی", "callback_data": "prompt:summarize"}],
    [{"text": "✍️ نوشتن متن", "callback_data": "prompt:writing"},
     {"text": "💡 ایده‌پردازی", "callback_data": "prompt:ideas"}],
    [{"text": "🏷 کپشن و هشتگ", "callback_data": "prompt:caption"},
     {"text": "🗺 برنامه‌ریزی", "callback_data": "prompt:planning"}],
]}
FILES_KEYBOARD = {"inline_keyboard": [
    [{"text": "📁 فایل‌های اخیر", "callback_data": "action:files:recent"}],
    [{"text": "🧠 یادداشت‌ها و حافظه", "callback_data": "action:files:memory"}],
    [{"text": "🔍 جستجو در فایل/حافظه", "callback_data": "prompt:file_search"}],
    [{"text": "📤 ارسال فایل برای بررسی", "callback_data": "action:files:upload_help"}],
]}
# the owner's AI model rule: newest free Google model first; on quota
# exhaustion fall back only one version older, never much older.
AI_TTS_MODEL = "gemini-3.8-flash-tts"
AI_TTS_FALLBACK = "gemini-3.1-flash-tts-preview"
AI_LIVE_MODEL = "gemini-4-live"
AI_LIVE_FALLBACK = "gemini-3-live"
AI_VOICE = "Kore"

SETTINGS_KEYBOARD = {"inline_keyboard": [
    [{"text": "🤖 تنظیمات هوش مصنوعی", "callback_data": "menu:ai_settings"}],
    [{"text": "🎙 صدای پاسخ: فقط Gemini", "callback_data": "setting:voice:gemini"}],
    [{"text": "🔔 گزارش خودکار: روشن", "callback_data": "setting:reports:on"},
     {"text": "🔕 گزارش خودکار: خاموش", "callback_data": "setting:reports:off"}],
    [{"text": "⚙️ وضعیت ربات و لاگ", "callback_data": "action:settings:status"}],
    [{"text": "🔄 ری‌استارت ربات", "callback_data": "action:settings:restart"}],
]}
ACTION_LABELS = {
 "tasks:active":"کارهای فعال","tasks:scheduled":"کارهای زمان‌بندی‌شده",
 "tasks:history":"تاریخچه کارها","tasks:approvals":"تأییدهای در انتظار",
 "reminders:list":"لیست یادآوری‌ها و زمان‌بندی‌ها",
 "files:recent":"فایل‌های اخیر","files:memory":"یادداشت‌ها و حافظه",
 "files:upload_help":"راهنمای ارسال فایل","settings:status":"وضعیت ربات و لاگ",
 "settings:restart":"ری‌استارت ربات",
}
PROMPT_LABELS = {
 "reminder":"یادآوری جدید (مثلاً: فردا ۹ صبح زنگ بزن)","schedule":"زمان‌بندی کار جدید",
 "web_search":"جستجوی وب","research":"تحقیق عمیق","news":"اخبار","weather":"آب‌وهوا",
 "shopping":"قیمت و خرید","translate":"ترجمه","summarize":"خلاصه‌سازی",
 "writing":"نوشتن متن","ideas":"ایده‌پردازی","caption":"کپشن و هشتگ",
 "planning":"برنامه‌ریزی","file_search":"جستجو در فایل/حافظه",
 "script":"سناریوی ویدیو","hook":"قلاب ویدیو","title_cover":"عنوان و کاور","voice_text":"متن گویندگی",
 "subtitle":"زیرنویس فارسی ویدیو",
 "subtitle_word":"زیرنویس کلمه‌به‌کلمه ترند","subtitle_box":"زیرنویس باکس مشکی",
 "subtitle_cinematic":"زیرنویس سینمایی مینیمال","subtitle_color":"زیرنویس رنگی پرانرژی",
 "subtitle_karaoke":"زیرنویس کارائوکه",
 "subtitle_custom":"سبک شخصی زیرنویس (اول گیف پیش‌نمایش بساز و تأیید بگیر، بعد روی ویدیو اعمال کن)",
 "gemini_chat":"کار در چت جمنای","gemini_image":"عکس با نانوبنانا در جمنای",
 "gemini_video":"ویدیو با اومنی در جمنای","gemini_story":"داستان و ویس طولانی با جمنای",
 "gemini_research":"تحقیق عمیق جمنای","gemini_studio":"کار در گوگل AI استودیو",
}
PENDING_PROMPT = {}
SETTINGS_PATH = os.path.join(BASE_DIR, "settings.json")

APPROVE_KEYBOARD = {"inline_keyboard": [[
    {"text": "✅ تأیید، ادامه بده", "callback_data": "approve"},
    {"text": "❌ رد، انجام نده", "callback_data": "reject"},
]]}

MEDIA_KIND_NAMES = {"image": "عکس", "video": "ویدیو"}
# After tapping ساخت عکس/ویدیو, the admin's next text/voice is the prompt.
PENDING_MEDIA = {}  # admin_id -> "image" | "video"

# Buttons/commands answered instantly by the bot itself (no agent needed).
INSTANT_TEXTS = {
    "/start", "/menu", "/help", "/status", "/ai",
    "📜 راهنما", "⚙️ وضعیت اتصال", f"💬 چت با {ASSISTANT_NAME}", "📝 کار جدید",
    "⏳ منتظر تأیید", "🎤 ویس", "🎤 پیام صوتی",
    "🗄 بکاپ", "📱 شبکه‌های اجتماعی", "📊 گزارش‌ها",
    "🎨 ساخت عکس", "🎬 ساخت ویدیو",
    "📋 کارهای من", "⏰ یادآوری و زمان‌بندی", "🔎 جستجو و تحقیق",
    "🧰 ابزارها", "🗂 فایل‌ها و حافظه", "🎛 تنظیمات",
    "🤖 تنظیمات هوش مصنوعی",
}
# Exact short greetings only — a task containing «سلام» must reach the agent.
INSTANT_EXACT = {"تست", "test", "سلام", f"سلام {ASSISTANT_NAME}", "خداحافظ", "میو"}

# ------------------------------------------------------------------- backup
ALLOWED_RESTORE = {"bot.py", "telegram.py", "msgstyle.py", "transcribe.py",
                   "README.md", "config.example.json"}
SUSPICIOUS_NAME_PARTS = ("token", "secret", "credential", "password",
                         "passwd", "api_key", "apikey", "private_key", ".env")
MAX_ZIP_BYTES = 20 * 1024 * 1024
MAX_ENTRY_BYTES = 5 * 1024 * 1024


class RestoreError(Exception):
    """Backup archive failed validation; message is safe to show the admin."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("redirect refused")


def _surrogate():
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN env var is not set")
    return token if token.startswith("bot") else "bot" + token


def call(method, payload=None, timeout=40):
    """Telegram Bot API call; surrogate stays unquoted in the path."""
    url = f"https://{HOST}/{_surrogate()}/{method}"
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    opener = urllib.request.build_opener(NoRedirect())
    for attempt in range(3):
        try:
            with opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            try:
                result = json.loads(exc.read().decode("utf-8", "replace"))
            except Exception:
                raise
        # Telegram 429: honour retry_after (Bot API limits guidance).
        params = result.get("parameters") or {}
        if result.get("error_code") == 429 and attempt < 2:
            time.sleep(min(int(params.get("retry_after") or 1), 30))
            continue
        return result


# (chat_id, message_id) of the update being handled; single-threaded
# polling, so replies can thread onto the admin's own message.
CURRENT = {"chat_id": None, "message_id": None}


def send(chat_id, text, reply_markup=None, reply_to=None):
    # Telegram caps text at 4096 chars; split long replies on line breaks.
    if len(text) > 4096:
        chunks, cur = [], ""
        for line in text.split("\n"):
            while len(line) > 4000:
                if cur: chunks.append(cur); cur = ""
                chunks.append(line[:4000]); line = line[4000:]
            if len(cur) + len(line) + 1 > 4000:
                chunks.append(cur); cur = line
            else:
                cur = f"{cur}\n{line}" if cur else line
        if cur: chunks.append(cur)
        result = None
        for i, chunk in enumerate(chunks):
            result = send(chat_id, chunk,
                          reply_markup if i == len(chunks) - 1 else None,
                          reply_to if i == 0 else None)
        return result
    # No keyboard by default: attaching one to every reply re-opens it.
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    if reply_to is None and CURRENT["chat_id"] == chat_id:
        reply_to = CURRENT["message_id"]
    if reply_to:
        payload["reply_parameters"] = {"message_id": reply_to}
    return call("sendMessage", payload)


def send_document(path, caption):
    url = f"https://{HOST}/{_surrogate()}/sendDocument"
    boundary = uuid.uuid4().hex
    with open(path, "rb") as f:
        data = f.read()
    body = b""
    for name, value in (("chat_id", str(ADMIN_ID)), ("caption", caption)):
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f"name=\"{name}\"\r\n\r\n{value}\r\n").encode()
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; "
             f"filename=\"{os.path.basename(path)}\"\r\n"
             "Content-Type: application/zip\r\n\r\n").encode() + data
    body += f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(request, timeout=120) as response:
        return json.load(response)


SUBTITLE_STYLES = {
    "word": "🔥 کلمه‌به‌کلمه ترند",
    "box": "⬛ باکس مشکی",
    "cinematic": "🎬 سینمایی مینیمال",
    "color": "🌈 رنگی پرانرژی",
    "karaoke": "🎤 کارائوکه",
}

def send_photo(path, caption):
    url = f"https://{HOST}/{_surrogate()}/sendPhoto"
    boundary = uuid.uuid4().hex
    with open(path, "rb") as f:
        data = f.read()
    body = b""
    for name, value in (("chat_id", str(ADMIN_ID)), ("caption", caption)):
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f"name=\"{name}\"\r\n\r\n{value}\r\n").encode()
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; "
             f"filename=\"{os.path.basename(path)}\"\r\n"
             "Content-Type: image/png\r\n\r\n").encode() + data
    body += f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(request, timeout=120) as response:
        return json.load(response)

def _save_config(cfg):
    path = CONFIG_PATH
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

def subtitle_style_keyboard():
    cfg = _config()
    default = cfg.get("subtitle_default") or ""
    favorites = cfg.get("subtitle_favorites") or []
    rows = []
    for key, label in SUBTITLE_STYLES.items():
        mark = " ✅پیش‌فرض" if key == default else (" ⭐" if key in favorites else "")
        rows.append([
            {"text": label + mark, "callback_data": f"subtitle_style:{key}"},
            {"text": "⭐", "callback_data": f"subtitle_fav:{key}"},
            {"text": "پیش‌فرض", "callback_data": f"subtitle_default:{key}"},
        ])
    rows.append([{"text": "🎨 شخصی‌سازی سبک من",
                  "callback_data": "subtitle_custom"}])
    return {"inline_keyboard": rows}

def send_animation(path, caption):
    url = f"https://{HOST}/{_surrogate()}/sendAnimation"
    boundary = uuid.uuid4().hex
    with open(path, "rb") as f:
        data = f.read()
    body = b""
    for name, value in (("chat_id", str(ADMIN_ID)), ("caption", caption)):
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f"name=\"{name}\"\r\n\r\n{value}\r\n").encode()
    body += (f"--{boundary}\r\nContent-Disposition: form-data; "
             f"name=\"animation\"; filename=\"{os.path.basename(path)}\"\r\n"
             "Content-Type: image/gif\r\n\r\n").encode() + data
    body += f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(request, timeout=120) as response:
        return json.load(response)

def download_telegram_file(file_id, dest):
    info = call("getFile", {"file_id": file_id})
    if not info.get("ok"):
        raise RestoreError("دانلود فایل از تلگرام ناموفق بود.")
    file_path = info["result"]["file_path"]
    url = f"https://{HOST}/file/{_surrogate()}/{file_path}"
    request = urllib.request.Request(url)
    opener = urllib.request.build_opener(NoRedirect())
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    size = 0
    with opener.open(request, timeout=120) as response, open(dest, "wb") as f:
        while True:
            chunk = response.read(65536)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_ZIP_BYTES:
                f.close()
                os.unlink(dest)
                raise RestoreError("حجم فایل بیش از حد مجاز (۲۰ مگابایت) است.")
            f.write(chunk)
    return dest


# -------------------------------------------------------------------- state
def load_offset():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f).get("offset")
    except (OSError, json.JSONDecodeError):
        return None


def save_offset(offset):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"offset": offset}, f)
    os.replace(tmp, STATE_PATH)


def queue_inbox(entry):
    if "message_id" not in entry and CURRENT["chat_id"] == entry.get("chat_id"):
        entry["message_id"] = CURRENT["message_id"]
    os.makedirs(os.path.dirname(INBOX_PATH), exist_ok=True)
    with open(INBOX_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# --- dynamic progress -------------------------------------------------
# A progress message is sent BEFORE queueing; its message_id and update
# instructions ride inside the inbox entry, so the worker edits the SAME
# message at real stages (25/50/75/90/100) instead of it freezing at the
# initial percent. A heartbeat thread adds elapsed time while pending and
# flips it to 100% once the entry lands in done.jsonl.
PROGRESS_PATH = os.path.join(BASE_DIR, "progress.json")
DONE_PATH = os.path.join(BASE_DIR, "done.jsonl")
PROGRESS = {}  # message_id -> {chat_id,title,kind,started,last_edit}


def _progress_state():
    try:
        with open(PROGRESS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def queue_with_progress(entry, chat_id, title, kind="build"):
    result = send(chat_id, ms.working(title, kind, 10))
    mid = ((result or {}).get("result") or {}).get("message_id")
    if mid:
        entry["progress_message_id"] = mid
        entry["progress_title"] = title
        entry["progress_instruction"] = (
            "پیام پیشرفت همین درخواست در تلگرام ارسال شده (message_id="
            f"{mid}). در مراحل واقعی کار همان پیام را با این دستور ویرایش کن: "
            "python3 ./bin/"
            f"telegram.py progress-update --chat-id {chat_id} "
            f"--message-id {mid} --title '{title}' --pct <25 شروع کار، "
            "50 میانه، 75 نزدیک پایان، 90 قبل از ارسال جواب، 100 بعد از "
            "ارسال جواب> --note '<مرحله فعلی>'")
        PROGRESS[mid] = {"chat_id": chat_id, "title": title, "kind": kind,
                         "started": time.time(), "last_edit": time.time()}
    queue_inbox(entry)


def _edit_progress(chat_id, mid, text):
    return call("editMessageText", {"chat_id": chat_id, "message_id": mid,
                                    "text": text})


def _progress_heartbeat():
    while True:
        time.sleep(20)
        try:
            def _read(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        return f.read()
                except OSError:
                    return ""
            inbox, done = _read(INBOX_PATH), _read(DONE_PATH)
            state = _progress_state()
            for mid, info in list(PROGRESS.items()):
                marker = f'"progress_message_id": {mid}'
                if marker in done:
                    _edit_progress(info["chat_id"], mid,
                                   ms.progress_msg(info["title"], 100))
                    PROGRESS.pop(mid, None)
                elif marker not in inbox and time.time() - info["started"] > 3600:
                    PROGRESS.pop(mid, None)  # stale; stop tracking
                elif time.time() - info["last_edit"] >= 40:
                    pct = int((state.get(str(mid)) or {}).get("pct") or 10)
                    mins = int((time.time() - info["started"]) // 60)
                    note = ("هنوز در حال انجامشه…"
                            + (f" ({mins} دقیقه گذشته)" if mins else ""))
                    _edit_progress(info["chat_id"], mid,
                                   ms.progress_msg(info["title"], pct, note))
                    info["last_edit"] = time.time()
        except Exception as exc:
            print("progress heartbeat error:", repr(exc), flush=True)


def pending_count():
    count = 0
    try:
        with open(INBOX_PATH, encoding="utf-8") as f:
            count += sum(1 for line in f if line.strip())
    except OSError:
        pass
    return count


def pending_approval_text():
    try:
        with open(PENDING_PATH, encoding="utf-8") as f:
            pending = json.load(f)
    except (OSError, json.JSONDecodeError):
        pending = None
    if pending:
        desc = pending.get("description") or pending.get("text") or ""
        return ("⏳ یک تأیید در انتظار داری"
                + (f":\n{desc}" if desc else "")
                + "\nبا دکمه‌های زیر پیش‌نمایش، یا با نوشتن «تأیید» / «رد» تصمیم بگیر.")
    return None


# ------------------------------------------------------------------- backup
WATCHDOG_INSTALL_MD = """# Watchdog
Run watchdog/watchdog.sh from cron/systemd every minute (or as a loop).
It restarts bot/bot.py if it is not running and reports new lines in
data/inbox.jsonl. See README.md. Never put tokens in the backup/repo.
"""


def make_backup(kind):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(BACKUP_DIR, f"{kind}-backup-{stamp}.zip")
    # Code backup = exactly the restorable whitelist. Tokens never included.
    files = [os.path.join(CONNECTOR_DIR, "bot", n)
             for n in ("bot.py", "telegram.py", "msgstyle.py", "transcribe.py")]
    files += [os.path.join(CONNECTOR_DIR, "README.md"),
              os.path.join(CONNECTOR_DIR, "config.example.json")]
    if kind == "full":
        files += [os.path.join(BASE_DIR, n) for n in
                  ("config.json", "state.json", "inbox.jsonl",
                   "done.jsonl", "pending.json")]
        files += [os.path.expanduser(f"~/{n}") for n in
                  ("MEMORY.md", "USER.md", "IDENTITY.md")]
        # Watchdog hook script (the owner asked 29 Dec 2026 to include it).
        files.append(os.path.expanduser(
            "~/hooks/scripts/telegram-bot-inbox-fast.sh"))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            if os.path.exists(f):
                z.write(f, os.path.basename(f))
        if kind == "full":
            # Self-install instructions so any Muse agent receiving this
            # backup registers the watchdog hook automatically (29 Dec 2026).
            z.writestr("INSTALL-WATCHDOG.md", WATCHDOG_INSTALL_MD)
    return path


def validate_backup_zip(path):
    """Validate a backup zip without writing anything.

    Returns ({allowed_basename: archive_name}, [ignored_basenames]).
    Raises RestoreError for traversal paths, credential/token-looking
    files, oversized entries, duplicates, or no restorable file at all.
    """
    if os.path.getsize(path) > MAX_ZIP_BYTES:
        raise RestoreError("حجم فایل زیپ بیش از حد مجاز (۲۰ مگابایت) است.")
    if not zipfile.is_zipfile(path):
        raise RestoreError("این فایل یک زیپ معتبر نیست.")
    entries, ignored, total = {}, [], 0
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            name = info.filename
            if info.is_dir():
                continue
            parts = name.replace("\\", "/").split("/")
            if (name.startswith(("/", "\\")) or ".." in parts
                    or (len(parts[0]) == 2 and parts[0].endswith(":"))):
                raise RestoreError(f"مسیر ناامن در زیپ رد شد: {name}")
            base = parts[-1]
            if any(p in base.lower() for p in SUSPICIOUS_NAME_PARTS):
                raise RestoreError(
                    "فایل مشکوک به اطلاعات ورود/توکن در زیپ هست و کل "
                    f"بازگردانی رد شد: {base}")
            if base not in ALLOWED_RESTORE:
                ignored.append(base)
                continue
            if base in entries:
                raise RestoreError(f"فایل تکراری در زیپ: {base}")
            if info.file_size > MAX_ENTRY_BYTES:
                raise RestoreError(f"حجم فایل {base} بیش از حد مجاز است.")
            total += info.file_size
            if total > MAX_ZIP_BYTES:
                raise RestoreError("حجم مجموع فایل‌های زیپ بیش از حد مجاز است.")
            entries[base] = name
    if not entries:
        raise RestoreError(
            "هیچ فایل قابل بازگردانی در زیپ پیدا نشد. فایل‌های مجاز: "
            + "، ".join(sorted(ALLOWED_RESTORE)))
    return entries, ignored


def restore_backup(path):
    """Restore whitelisted files from a validated backup zip.

    Syntax-checks Python before writing, backs up current code first,
    writes atomically. Returns (restored, ignored, pre_restore_name).
    """
    entries, ignored = validate_backup_zip(path)
    contents = {}
    with zipfile.ZipFile(path) as z:
        for base, name in entries.items():
            data = z.read(name)
            if base.endswith(".py"):
                try:
                    compile(data, base, "exec")
                except SyntaxError as exc:
                    raise RestoreError(
                        f"فایل {base} خطای نحوی دارد و بازگردانی انجام نشد: {exc}")
            contents[base] = data
    pre_restore = make_backup("pre-restore")
    restored = []
    for base, data in contents.items():
        target_dir = (CONNECTOR_DIR if base in ("README.md", "config.example.json")
                      else os.path.join(CONNECTOR_DIR, "bot"))
        target = os.path.join(target_dir, base)
        tmp = target + ".restore-tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
        restored.append(base)
    return sorted(restored), ignored, os.path.basename(pre_restore)


def do_restore_and_report(path, source_label):
    try:
        restored, ignored, pre_restore = restore_backup(path)
    except RestoreError as exc:
        send(ADMIN_ID, f"❌ بازگردانی انجام نشد.\n{exc}", BACKUP_KEYBOARD)
        return False
    except Exception as exc:  # never crash polling
        print("restore error:", repr(exc), flush=True)
        send(ADMIN_ID, "❌ بازگردانی با خطای غیرمنتظره متوقف شد؛ کد فعلی "
                       "دست‌نخورده ماند.", BACKUP_KEYBOARD)
        return False
    queue_with_progress({
        "chat_id": ADMIN_ID, "type": "restore_restart",
        "text": (f"بازگردانی بکاپ ربات تلگرام از {source_label} انجام شد "
                 f"(فایل‌ها: {', '.join(restored)}). ربات را تمیز ری‌استارت کن، "
                 "getMe را بررسی کن و نتیجه را در تلگرام به ادمین گزارش بده."),
        "date": None,
    })
    text = (f"بازگردانی انجام شد ♻️ از {source_label}\n"
            f"فایل‌های بازگردانی‌شده: {', '.join(restored)}\n"
            f"قبل از بازگردانی، از کد فعلی بکاپ گرفته شد: {pre_restore}\n")
    if ignored:
        text += f"فایل‌های خارج از لیست مجاز نادیده گرفته شدند: {', '.join(ignored)}\n"
    text += ("برای اعمال کامل، ربات باید ری‌استارت بشه؛ درخواست ری‌استارت و "
             f"بررسی خودکار برای {ASSISTANT_NAME} ثبت شد و نتیجه همین‌جا میاد 🐱")
    send(ADMIN_ID, text)
    return True


# -------------------------------------------------------------------- queue
def queue_media(kind, prompt=None, voice=None, update_id=None, date=None):
    name = MEDIA_KIND_NAMES[kind]
    send_cmd = "send-photo" if kind == "image" else "send-video"
    if voice is not None:
        instruction = (f"درخواست ساخت {name} از ربات تلگرام: پیام صوتی پیوست "
                       f"(file_id={voice.get('file_id')}) را اول دانلود و رونویسی کن؛ "
                       f"متن رونویسی‌شده پرامپت ساخت {name} است. {name} را بساز و "
                       f"نتیجه را با telegram.py {send_cmd} --chat-id {ADMIN_ID} "
                       "همین‌جا در تلگرام برای ادمین بفرست.")
    else:
        instruction = (f"درخواست ساخت {name} از ربات تلگرام با این پرامپت: {prompt}\n"
                       f"{name} را بساز و نتیجه را با telegram.py {send_cmd} "
                       f"--chat-id {ADMIN_ID} همین‌جا در تلگرام برای ادمین بفرست.")
    if kind == "video":
        instruction += ("\nنکته: ساخت ویدیوی واقعی ممکن است به‌خاطر محدودیت "
                        "منطقه‌ای حساب در دسترس نباشد؛ اگر خطا داد، شفاف در "
                        "تلگرام بگو و عکسِ زوم‌دار را به‌جای ویدیو نفرست.")
    queue_inbox({
        "update_id": update_id, "chat_id": ADMIN_ID, "type": "media",
        "kind": kind, "prompt": prompt,
        "voice_file_id": (voice or {}).get("file_id"),
        "voice_duration": (voice or {}).get("duration"),
        "text": instruction, "date": date,
    })


def save_setting(key, value):
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f: data=json.load(f)
    except Exception: data={}
    data[key]=value
    with open(SETTINGS_PATH,"w",encoding="utf-8") as f: json.dump(data,f,ensure_ascii=False)

def load_settings():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f: return json.load(f)
    except Exception:
        return {}

def ai_voice_mode():
    mode = load_settings().get("voice_mode", "live")
    return mode if mode in ("tts", "live") else "live"

def ai_settings_text():
    mode = ai_voice_mode()
    mode_label = "Gemini Live 🎙" if mode == "live" else "Gemini TTS 🔊"
    return ("🤖 تنظیمات هوش مصنوعی\n\n"
            f"🎙 مدل Live (اصلی): {AI_LIVE_MODEL}\n"
            f"↩️ جایگزین Live: {AI_LIVE_FALLBACK}\n"
            f"🔊 مدل TTS (اصلی): {AI_TTS_MODEL}\n"
            f"↩️ جایگزین TTS: {AI_TTS_FALLBACK}\n"
            f"🗣 صدا: {AI_VOICE}\n"
            f"✅ حالت پاسخ صوتی فعلی: {mode_label}\n"
            "🔑 کلید API جمنای: وصل است (در صندوق امن Muse، اینجا نمایش داده نمی‌شود)\n\n"
            "قانون مدل‌ها: همیشه جدیدترین مدل رایگان گوگل اول استفاده می‌شه؛ "
            "اگه سهمیه رایگانش تموم بشه، فقط یک نسخه قدیمی‌تر میاد، نه خیلی قدیمی‌تر.")

def ai_settings_keyboard():
    mode = ai_voice_mode()
    return {"inline_keyboard": [
        [{"text": ("✅ پاسخ صوتی با Live" if mode == "live"
                   else "🎙 پاسخ صوتی با Live"),
          "callback_data": "ai_setting:voice_mode:live"},
         {"text": ("✅ پاسخ صوتی با TTS" if mode == "tts"
                   else "🔊 پاسخ صوتی با TTS"),
          "callback_data": "ai_setting:voice_mode:tts"}],
        [{"text": "🔑 تغییر کلید API جمنای", "callback_data": "ai_setting:api_key"}],
        [{"text": "🔄 تازه‌سازی وضعیت", "callback_data": "ai_setting:refresh"}],
        [{"text": "🔙 برگشت به تنظیمات", "callback_data": "menu:settings"}],
    ]}

def queue_action(key, update_id=None, prompt=None):
    label=ACTION_LABELS.get(key) or PROMPT_LABELS.get(key) or key
    text=f"درخواست از ربات تلگرام: {label}."
    if key in ("page_status", "weekly_report", "view_alert",
               "comments_analysis", "stories_24h", "competitor"):
        text += (" گزارش را تمیز و طراحی‌شده بفرست: تیتر کوتاه، بخش‌های جدا با "
                 "ایموجی، اعداد درشت و خوانا، نتیجه‌گیری یک‌خطی. برای اعداد "
                 "قابل مقایسه نمودار بساز با "
                 "bot/stats_chart.py (optional, not included) و عکس نمودار را با "
                 "telegram.py send-photo در تلگرام بفرست، بعد متن خلاصه را.")
    if prompt: text+=f"\nتوضیح کاربر: {prompt}"
    if key.startswith("gemini_"):
        text+=(" این کار را در محیط جمنای انجام بده، نه مستقیم: در مرورگر ابری Muse "
               "gemini.google.com (یا aistudio.google.com برای AI استودیو) را باز کن، "
               "یک چت جدید بساز و درخواست کاربر را همان‌جا به جمنای بده؛ از امکانات و "
               "پلن حساب خودش (رایگان/پرو/اولترا) و جدیدترین مدل موجود در همان محیط "
               "استفاده کن (عکس: نانوبنانا، ویدیو: اومنی). منتظر کامل شدن بمان، خروجی "
               "را دانلود کن و فایل/نتیجه را همین‌جا در تلگرام برایش بفرست. اگر ورود "
               "به حساب لازم بود، رمز/کد نخواه؛ به کاربر بگو یک بار خودش در مرورگر "
               "زنده وارد شود.")
    else:
        text+=" این را با دسترسی موجود انجام بده و نتیجه را همین‌جا در تلگرام گزارش کن؛ قبل از اقدام عمومی/ارسال خارجی، پیش‌نمایش را با دکمه تأیید بفرست."
    queue_inbox({"update_id":update_id,"chat_id":ADMIN_ID,"type":"action","action":key,"prompt":prompt,"text":text,"date":None})

def queue_social(platform, action, update_id=None):
    label = SOCIAL_ACTION_NAMES[action]
    queue_inbox({
        "update_id": update_id, "chat_id": ADMIN_ID, "type": "social",
        "platform": platform, "action": action,
        "text": (f"درخواست شبکه اجتماعی از ربات تلگرام: "
                 f"{PLATFORM_NAMES[platform]} — {label}. "
                 "این کار را با دسترسی موجود انجام بده؛ قبل از انتشار یا هر "
                 "اقدام عمومی، پیش‌نمایش را در تلگرام با دکمه‌های تأیید/رد "
                 "برای ادمین بفرست و نتیجه را همین‌جا در تلگرام گزارش کن."),
        "date": None,
    })


def queue_report(kind, update_id=None):
    queue_inbox({
        "update_id": update_id, "chat_id": ADMIN_ID, "type": "report",
        "action": kind,
        "text": (f"درخواست گزارش از ربات تلگرام: {REPORT_LABELS[kind]}. "
                 "آخرین وضعیت و گزارش‌های مربوط، از جمله نتیجه تسک‌های "
                 "زمان‌بندی‌شده، را همین‌جا در تلگرام بفرست."),
        "date": None,
    })


# --------------------------------------------------------------------- text
WELCOME = ("سلام {name}! من {assistant}‌ام 🐱\n"
           "اینجا محیط کاری ما توی تلگرامه؛ مثل واتس‌اپ باهام حرف بزن:\n"
           "• متن بدی، متن جواب می‌دم\n"
           "• ویس بدی، ویس جواب می‌دم 🎤\n"
           "• عکس، کار، گزارش و شبکه‌های اجتماعی هم از منوی زیر همین پیام.\n"
           "منو رو با «🔽 بستن منو» ببند؛ هر وقت خواستی /menu رو بزن.\n"
           "هر کاری داری مستقیم بنویس یا ویس بفرست.")

HELP = (f"راهنمای {ASSISTANT_NAME} 🐱\n\n"
        f"💬 چت با {ASSISTANT_NAME} — گفتگوی کلی؛ متن→متن، ویس→ویس. وسط چت کاری بگی انجامش می‌دم.\n"
        "📝 کار جدید — کارت رو بنویس؛ مثلاً «یه پست اینستاگرام برای ۹ شب زمان‌بندی کن».\n"
        f"🚀 مینی‌اپ {ASSISTANT_NAME} — محیط شبیه Muse با همه امکانات. برای ویس، دکمه میکروفون تلگرام رو هر جا نگه دار و حرف بزن؛ با صدای Gemini جواب می‌دم.\n"
        "🎨 ساخت عکس / 🎬 ساخت ویدیو — دکمه رو بزن و توضیح بده چی بسازم (متن یا ویس). "
        "مستقیم هم می‌شه: «عکس بساز: ...»\n"
        "📱 شبکه‌های اجتماعی — اینستاگرام و فیسبوک: وضعیت ورود، پست‌ها، کامنت‌ها، "
        "انتشار/زمان‌بندی، استوری، پاسخ به کامنت، گزارش عملکرد. قبل از هر اقدام عمومی "
        "پیش‌نمایش برای تأییدت همین‌جا میاد.\n"
        "📊 گزارش‌ها — آخرین گزارش و گزارش تسک‌های زمان‌بندی‌شده؛ گزارش‌ها خودکار هم "
        "همین‌جا ارسال می‌شن.\n"
        "⏳ منتظر تأیید — کارهای در صف و تأییدهای در انتظار.\n"
        "👤 پروفایل و سهمیه — وضعیت اشتراک، مصرف و ریست سهمیه.\n"
        "🗄 بکاپ — بکاپ کد/پشتیبان کامل (توکن هیچ‌وقت داخل بکاپ نیست) و بازگردانی "
        "از لیست یا با فرستادن فایل زیپ.\n"
        "⚙️ وضعیت اتصال — وصل بودن ربات.\n"
        "📋 کارهای من — کارهای فعال، زمان‌بندی‌شده، تاریخچه و تأییدها.\n"
        "⏰ یادآوری و زمان‌بندی — یادآوری یا کار زمان‌دار بساز و لیستشان را ببین.\n"
        "🔎 جستجو و تحقیق — وب، تحقیق، اخبار، آب‌وهوا، قیمت و خرید.\n"
        "🧰 ابزارها — ترجمه، خلاصه، نوشتن، ایده، کپشن/هشتگ و برنامه‌ریزی.\n"
        "🗂 فایل‌ها و حافظه — فایل‌های اخیر، یادداشت‌ها و جستجو در آن‌ها؛ فایل/عکس هم بفرست بررسی می‌کنم.\n"
        "🎛 تنظیمات — صدای پاسخ فقط Gemini، گزارش خودکار، وضعیت و ری‌استارت ربات.\n"
        "🤖 تنظیمات هوش مصنوعی (/ai) — مدل‌های Gemini Live و TTS و انتخاب حالت پاسخ صوتی؛ "
        "همیشه جدیدترین مدل رایگان اول، جایگزین فقط یک نسخه قدیمی‌تر.\n\n"
        "تأیید محتواها (مثل پست) همین‌جا با دکمه ✅/❌ انجام می‌شه؛ پرداخت و تأییدهای "
        "امنیتی فقط داخل خود Muse انجام می‌شن.")


def instant_reply(text, first_name):
    t = text.strip()
    if t.startswith("/start") or t == "/menu":
        return WELCOME.format(name=first_name, assistant=ASSISTANT_NAME)
    if t.startswith("/help") or t == "📜 راهنما":
        return HELP
    if t in ("⚙️ وضعیت اتصال", "/status"):
        return ("✅ ربات the Telegram bot وصله و در حال اجراست.\n"
                f"ادمین: تو ({ADMIN_ID}) 🐱\n"
                f"پیام در صف پردازش: {pending_count()}")
    if t == MENU_LABELS["chat"]:
        return ("اینجا محیط گفتگوی کلی ماست 🐱\n"
                "متن بدی متن جواب می‌دم، ویس بدی ویس جواب می‌دم.\n"
                "اگه وسط چت کاری بگی، خودم متوجه می‌شم و انجامش می‌دم.")
    if t in (MENU_LABELS["miniapp"], "/miniapp"):
        if _miniapp_url():
            return (f"🚀 مینی‌اپ {ASSISTANT_NAME} آماده است؛ از دکمه مینی‌اپ در منو بازش کن 🐱")
        return (f"🚀 مینی‌اپ {ASSISTANT_NAME} ساخته شده: محیط شبیه Muse با چت، کار، عکس/ویدیو، "
                "اینستاگرام/فیسبوک، گزارش، سهمیه، بکاپ و تنظیمات.\n"
                "برای بازشدن داخل تلگرام به یک آدرس HTTPS عمومی نیاز دارد؛ به محض "
                "وصل‌شدن میزبانی، همین دکمه مستقیم مینی‌اپ را باز می‌کند. فایلش را "
                "همین‌جا برایت می‌فرستم تا ببینی 🐱")
    if t in ("🎤 ویس", "🎤 پیام صوتی"):
        return ("دکمه میکروفون پایین صفحه تلگرام رو نگه دار و حرف بزن 🎤\n"
                "ویست رو گوش می‌دم و جواب رو با صدای Gemini همین‌جا می‌فرستم.")
    if t == "📝 کار جدید":
        return ("کارت رو همین‌جا بنویس و بفرست 🐱\n"
                "مثلاً: «یه پست اینستاگرام برای ساعت ۹ شب زمان‌بندی کن» "
                "یا «از فلان سایت قیمت بگیر».")
    if t == "⏳ منتظر تأیید":
        approval = pending_approval_text()
        n = pending_count()
        parts = []
        if approval:
            parts.append(approval)
        if n:
            parts.append(f"⏳ {n} پیام در صف پردازش داری؛ جوابشون همین‌جا میاد.")
        return "\n".join(parts) if parts else "✅ کاری منتظر تأیید یا پردازش نداری."
    if t in ("تست", "test"):
        return ms.section("تست موفق", "ربات وصله و فوری جواب می‌ده 🐱", "done")
    if t in ("سلام", f"سلام {ASSISTANT_NAME}", "میو"):
        return f"{random.choice(ms.GREETINGS)} {first_name}! {random.choice(['میو 🐱','🐾✨','🌙🐱'])} چطوری؟"
    if t == "خداحافظ":
        return random.choice(["خداحافظ! میو 🐾","فعلاً خداحافظ 🌙🐱","به امید دیدار ✨🐾"])
    return None


def social_platform_keyboard(platform):
    rows, row = [], []
    for action, label in SOCIAL_ACTIONS:
        row.append({"text": label, "callback_data": f"social:{platform}:{action}"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "🔙 برگشت", "callback_data": "social_menu:root"}])
    return {"inline_keyboard": rows}


# ----------------------------------------------------------------- handlers
def handle_callback(update, callback):
    _msg = callback.get("message") or {}
    CURRENT["chat_id"] = (_msg.get("chat") or {}).get("id")
    CURRENT["message_id"] = _msg.get("message_id")
    sender_id = (callback.get("from") or {}).get("id")
    data = callback.get("data") or ""
    call("answerCallbackQuery", {"callback_query_id": callback["id"]})
    if sender_id != ADMIN_ID:
        return
    if data == "menu_close":
        try:
            call("editMessageReplyMarkup",
                 {"chat_id": ADMIN_ID,
                  "message_id": _msg.get("message_id"),
                  "reply_markup": {"inline_keyboard": []}})
        except Exception as exc:
            print("menu_close error:", repr(exc), flush=True)
    elif data == "menu_root":
        send(ADMIN_ID, "منوی اصلی 🐱 کدوم دسته؟", KEYBOARD)
    elif data.startswith("cat:"):
        cat_key = data.split(":", 1)[1]
        if cat_key in CATEGORIES:
            send(ADMIN_ID, f"{CATEGORIES[cat_key][0]}\nکدوم رو می‌خوای؟",
                 category_keyboard(cat_key))
    elif data.startswith("menu:"):
        label = MENU_LABELS.get(data.split(":", 1)[1])
        if label:
            handle_message(update, {
                "chat": {"id": ADMIN_ID},
                "from": {"id": ADMIN_ID,
                         "first_name": (callback.get("from") or {}).get(
                             "first_name", "دوست من")},
                "text": label, "message_id": None})
    elif data == "social_menu:root":
        send(ADMIN_ID, "📱 شبکه‌های اجتماعی\nکدوم پلتفرم رو بررسی کنم؟",
             SOCIAL_KEYBOARD)
    elif data.startswith("social_menu:"):
        platform = data.split(":", 1)[1]
        if platform in PLATFORM_NAMES:
            send(ADMIN_ID, f"{PLATFORM_NAMES[platform]} 📱\nچی رو بررسی یا انجام بدم؟",
                 social_platform_keyboard(platform))
    elif data.startswith("social:"):
        parts = data.split(":", 2)
        if (len(parts) == 3 and parts[1] in PLATFORM_NAMES
                and parts[2] in SOCIAL_ACTION_NAMES):
            platform, action = parts[1], parts[2]
            queue_social(platform, action, update["update_id"])
            send(ADMIN_ID, f"ثبت شد ✅ {PLATFORM_NAMES[platform]} — "
                           f"{SOCIAL_ACTION_NAMES[action]}\n"
                           "دارم بررسیش می‌کنم؛ نتیجه یا پیش‌نمایش تأیید همین‌جا میاد 🐱")
    elif data.startswith("subtitle_fav:"):
        key = data.split(":", 1)[1]
        cfg = _config()
        favorites = cfg.get("subtitle_favorites") or []
        if key in favorites:
            favorites.remove(key)
            note = "از علاقه‌مندی‌ها حذف شد"
        else:
            favorites.append(key)
            note = "به علاقه‌مندی‌ها اضافه شد ⭐"
        cfg["subtitle_favorites"] = favorites
        _save_config(cfg)
        send(ADMIN_ID, f"سبک «{SUBTITLE_STYLES.get(key, key)}» {note}",
             subtitle_style_keyboard())
    elif data.startswith("subtitle_default:"):
        key = data.split(":", 1)[1]
        cfg = _config()
        cfg["subtitle_default"] = key
        _save_config(cfg)
        send(ADMIN_ID, f"سبک «{SUBTITLE_STYLES.get(key, key)}» پیش‌فرض شد ✅\n"
                       "از این به بعد هر ویدیویی بفرستی، بدون انتخاب سبک، "
                       "با همین سبک زیرنویس می‌خوره.",
             subtitle_style_keyboard())
    elif data == "subtitle_custom":
        PENDING_PROMPT[sender_id] = "subtitle_custom"
        send(ADMIN_ID, "🎨 سبک شخصی خودت رو توصیف کن:\n"
                       "رنگ متن، اندازه، فونت (درشت/نازک)، باکس یا حاشیه، "
                       "جای زیرنویس (پایین/وسط) و کلمه‌به‌کلمه یا جمله‌ای.\n"
                       "بعدش یه گیف پیش‌نمایش از سبکت می‌سازم و نشونت می‌دم؛ "
                       "تأیید کنی روی ویدیوت اعمالش می‌کنم ✅")
    elif data.startswith("subtitle_style:"):
        key = data.split(":", 1)[1]
        if key in SUBTITLE_STYLES:
            gif = os.path.join(BASE_DIR, "subtitle-styles", f"{key}.gif")
            if os.path.exists(gif):
                try:
                    send_animation(gif, f"پیش‌نمایش سبک {SUBTITLE_STYLES[key]}")
                except Exception:
                    pass
            PENDING_PROMPT[sender_id] = f"subtitle_{key}"
            send(ADMIN_ID, f"سبک «{SUBTITLE_STYLES[key]}» انتخاب شد ✅\n"
                           "حالا فایل ویدیو رو بفرست تا زیرنویس فارسی رو با همین "
                           "سبک روش بزنم و ویدیو + فایل زیرنویس (SRT/ASS) رو تحویل بدم 🎬")
    elif data.startswith("prompt:"):
        key=data.split(":",1)[1]
        if key == "subtitle":
            send(ADMIN_ID, "💬 زیرنویس ویدیو\nپیش‌نمایش سبک‌های ترند رو می‌فرستم؛ "
                           "یکی رو انتخاب کن، بعد ویدیو رو بفرست 👇")
            for skey, label in SUBTITLE_STYLES.items():
                preview = os.path.join(BASE_DIR, "subtitle-styles", f"{skey}.gif")
                if os.path.exists(preview):
                    try:
                        send_animation(preview, label)
                    except Exception:
                        pass
            send(ADMIN_ID, "کدوم سبک؟ 👇", subtitle_style_keyboard())
        elif key in PROMPT_LABELS:
            PENDING_PROMPT[sender_id]=key
            send(ADMIN_ID, f"{PROMPT_LABELS[key]}\nتوضیحش را در پیام بعدی بنویس یا ویس بفرست 🐱")
    elif data.startswith("action:"):
        key=data.split(":",1)[1]
        if key=="files:upload_help":
            send(ADMIN_ID,"فایل یا عکس را همین‌جا بفرست و در توضیحش بنویس چه کارش کنم 📎\nفایل زیپ بکاپ خودکار برای بازگردانی بررسی می‌شود.")
        elif key in ACTION_LABELS:
            queue_action(key, update["update_id"])
            send(ADMIN_ID,f"ثبت شد ✅ {ACTION_LABELS[key]}\nنتیجه همین‌جا می‌آید 🐱")
    elif data.startswith("ai_setting:"):
        parts=data.split(":")
        if data=="ai_setting:api_key":
            queue_inbox({"update_id":update["update_id"],"chat_id":ADMIN_ID,
                         "type":"api_key_change",
                         "text":("درخواست تغییر کلید API جمنای از ربات تلگرام: "
                                 "کادر امن ورود کلید را در Muse برای کاربر باز کن تا کلید جدید "
                                 "Gemini را خودش در متغیر محیطی وارد کند. "
                                 "کلید را هرگز در چت تلگرام یا Muse نخواه و نمایش نده. "
                                 "بعد از اتصال، با یک تست کوتاه صدا تأیید کن و نتیجه را "
                                 "همین‌جا در تلگرام گزارش کن."),
                         "date":None})
            send(ADMIN_ID,"🔑 برای امنیت، کلید API رو اینجا توی تلگرام نفرست.\n"
                          "درخواستت ثبت شد؛ کادر امن ورود کلید در Muse برات باز می‌شه، "
                          "کلید جدید جمنای رو اونجا وارد کن تا جایگزین قبلی بشه 🐱")
        elif len(parts)==3 and parts[1]=="voice_mode" and parts[2] in ("tts","live"):
            save_setting("voice_mode", parts[2])
            label = "Gemini Live 🎙" if parts[2]=="live" else "Gemini TTS 🔊"
            send(ADMIN_ID, f"حالت پاسخ صوتی ذخیره شد ✅ {label}\n\n"
                           + ai_settings_text(), ai_settings_keyboard())
        else:
            send(ADMIN_ID, ai_settings_text(), ai_settings_keyboard())
    elif data.startswith("setting:"):
        parts=data.split(":")
        if len(parts)==3:
            save_setting(parts[1],parts[2])
            queue_action(f"settings:{parts[1]}={parts[2]}",update["update_id"])
            send(ADMIN_ID,f"تنظیمات ذخیره شد ✅ {parts[1]} = {parts[2]}")
    elif data.startswith("reports:"):
        kind = data.split(":", 1)[1]
        if kind in REPORT_LABELS:
            queue_report(kind, update["update_id"])
            send(ADMIN_ID, f"ثبت شد ✅ {REPORT_LABELS[kind]}\n"
                           "گزارش رو آماده می‌کنم و همین‌جا می‌فرستم 📊")
    elif data in ("backup_code", "backup_full"):
        kind = "code" if data == "backup_code" else "full"
        path = make_backup(kind)
        if kind == "code":
            caption = ("بکاپ کد ربات آماده شد 🗄\n"
                       "داخل زیپ: bot.py, telegram.py, transcribe.py, "
                       "CONNECTOR.md, connector.yaml (توکن داخلش نیست).\n"
                       "بازگردانی: «🗄 بکاپ» ← «♻️ بازگردانی از لیست»، یا همین "
                       "فایل زیپ رو برای ربات بفرست.")
        else:
            caption = ("پشتیبان کامل آماده شد 🗄\n"
                       "داخل زیپ: کد ربات + تنظیمات/وضعیت ربات + فایل‌های حافظه "
                       "(توکن داخلش نیست). بازگردانی فقط فایل‌های کد مجاز رو برمی‌گردونه.\n"
                       "بازگردانی: «🗄 بکاپ» ← «♻️ بازگردانی از لیست»، یا همین "
                       "فایل زیپ رو برای ربات بفرست.")
        send_document(path, caption)
    elif data == "restore_upload":
        send(ADMIN_ID,
             "📤 بازگردانی از فایل زیپ\n"
             "فایل زیپ بکاپ رو همین‌جا به‌صورت فایل (Document) برای ربات بفرست. "
             "ربات اول زیپ رو بررسی می‌کنه: فقط bot.py, telegram.py, "
             "transcribe.py, CONNECTOR.md و connector.yaml بازگردانی می‌شن؛ "
             "فایل توکن/اطلاعات ورود یا مسیر ناامن باعث رد شدن کل زیپ می‌شه. "
             "قبل از بازگردانی هم از کد فعلی بکاپ گرفته می‌شه.",
             BACKUP_KEYBOARD)
    elif data == "restore_list":
        files = sorted(glob.glob(os.path.join(BACKUP_DIR, "*.zip")),
                       key=os.path.getmtime, reverse=True)[:8]
        if not files:
            send(ADMIN_ID, "هنوز بکاپی روی سرور نیست. اول از همین منو بکاپ بگیر، "
                           "یا فایل زیپ بکاپ رو همین‌جا برای ربات بفرست 📤",
                 BACKUP_KEYBOARD)
        else:
            rows = []
            for f in files:
                stamp = datetime.fromtimestamp(
                    os.path.getmtime(f)).strftime("%Y-%m-%d %H:%M")
                size_kb = max(1, os.path.getsize(f) // 1024)
                rows.append([{
                    "text": f"♻️ {os.path.basename(f)} ({stamp}، {size_kb}KB)",
                    "callback_data": "restore:" + os.path.basename(f)}])
            send(ADMIN_ID, "♻️ بازگردانی بکاپ\nکدوم بکاپ بازگردانی بشه؟ قبل از "
                           "بازگردانی از کد فعلی بکاپ گرفته می‌شه.\nاگه فایل زیپ "
                           "رو خودت داری، می‌تونی همون رو همین‌جا برای ربات بفرستی 📤",
                 {"inline_keyboard": rows})
    elif data.startswith("restore:"):
        filename = os.path.basename(data.split(":", 1)[1])
        path = os.path.join(BACKUP_DIR, filename)
        if not os.path.isfile(path):
            send(ADMIN_ID, "این بکاپ پیدا نشد؛ دوباره از «♻️ بازگردانی از لیست» "
                           "لیست رو بگیر.", BACKUP_KEYBOARD)
        else:
            do_restore_and_report(path, f"لیست بکاپ‌ها ({filename})")
    elif data in ("approve", "reject"):
        text = "تأیید، ادامه بده" if data == "approve" else "رد، انجام نده"
        queue_inbox({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "approval", "decision": data,
                     "text": text, "date": None})
        send(ADMIN_ID, f"ثبت شد: {text} 🐱")


def handle_document(update, message, sender_id, first_name):
    chat_id = message["chat"]["id"]
    document = message["document"]
    if sender_id != ADMIN_ID:
        send(chat_id, "⛔ دسترسی غیرمجاز. این ربات فقط برای ادمین تعریف‌شده است.")
        send(ADMIN_ID, f"فایل جدید برای ربات از {first_name} ({sender_id}) رسید و رد شد.")
        return
    file_name = os.path.basename(document.get("file_name") or "")
    if not file_name.lower().endswith(".zip"):
        # Non-zip document: queue for the agent instead of rejecting.
        queue_inbox({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "document", "file_id": document.get("file_id"),
                     "file_name": file_name,
                     "caption": message.get("caption"),
                     "text": f"ادمین فایل فرستاد: {file_name}"
                             + (f"\nتوضیح: {message['caption']}"
                                if message.get("caption") else ""),
                     "date": message.get("date")})
        send(ADMIN_ID, f"فایل رسید 📎 {file_name}\nبررسیش می‌کنم و جواب می‌دم 🐱")
        return
    if (document.get("file_size") or 0) > MAX_ZIP_BYTES:
        send(ADMIN_ID, "❌ حجم فایل زیپ بیش از حد مجاز (۲۰ مگابایت) است.",
             BACKUP_KEYBOARD)
        return
    send(ADMIN_ID, f"فایل زیپ رسید 📤 دارم بررسیش می‌کنم: {file_name}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(BACKUP_DIR, "uploads", f"uploaded-{stamp}-{file_name}")
    try:
        download_telegram_file(document.get("file_id"), dest)
    except RestoreError as exc:
        send(ADMIN_ID, f"❌ {exc}", BACKUP_KEYBOARD)
        return
    except Exception as exc:
        print("document download error:", repr(exc), flush=True)
        send(ADMIN_ID, "❌ دانلود فایل زیپ از تلگرام ناموفق بود؛ دوباره بفرست.",
             BACKUP_KEYBOARD)
        return
    do_restore_and_report(dest, f"فایل زیپ ارسالی ({file_name})")


def deny_non_admin(chat_id, sender_id, first_name, what):
    send(chat_id, "⛔ دسترسی غیرمجاز. این ربات فقط برای ادمین تعریف‌شده است.")
    send(ADMIN_ID, f"{what} جدید برای ربات از {first_name} ({sender_id}) رسید و رد شد.")
    print(f"denied {sender_id}", flush=True)


def handle_message(update, message):
    chat_id = (message.get("chat") or {}).get("id")
    CURRENT["chat_id"], CURRENT["message_id"] = chat_id, message.get("message_id")
    if chat_id is None:
        return
    sender_id = (message.get("from") or {}).get("id")
    first_name = (message.get("from") or {}).get("first_name", "دوست من")
    text, voice = message.get("text"), message.get("voice")
    web_app_data = (message.get("web_app_data") or {}).get("data")
    if web_app_data:
        if sender_id != ADMIN_ID:
            deny_non_admin(chat_id, sender_id, first_name, "مینی‌اپ")
            return
        try:
            payload = json.loads(web_app_data)
            task_text = str(payload.get("text") or "").strip()
        except Exception:
            task_text = str(web_app_data).strip()
        if task_text:
            queue_inbox({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                         "type": "miniapp", "text": task_text,
                         "date": message.get("date")})
            send(chat_id, "از مینی‌اپ رسید 🚀 دارم انجامش می‌دم 🐱")
        return
    document, photo = message.get("document"), message.get("photo")

    if document is not None:
        handle_document(update, message, sender_id, first_name)
        return
    if voice is not None:
        if sender_id != ADMIN_ID:
            deny_non_admin(chat_id, sender_id, first_name, "ویس")
            return
        if sender_id in PENDING_MEDIA:
            kind = PENDING_MEDIA.pop(sender_id)
            queue_media(kind, voice=voice, update_id=update["update_id"],
                        date=message.get("date"))
            send(chat_id, f"ثبت شد ✅ ویس‌ت رو گوش می‌دم و "
                          f"{MEDIA_KIND_NAMES[kind]} رو می‌سازم؛ نتیجه همین‌جا میاد 🐱")
            return
        if sender_id in PENDING_PROMPT:
            key=PENDING_PROMPT.pop(sender_id)
            queue_inbox({"update_id":update["update_id"],"chat_id":ADMIN_ID,"type":"voice_action","action":key,"file_id":voice.get("file_id"),"duration":voice.get("duration"),"text":f"درخواست {PROMPT_LABELS.get(key,key)} با ویس پیوست؛ اول رونویسی کن، انجام بده و نتیجه را در تلگرام بفرست.","date":message.get("date")})
            send(chat_id,"ثبت شد ✅ ویس را گوش می‌دهم و انجامش می‌دهم 🐱")
            return
        queue_inbox({"update_id": update["update_id"], "chat_id": chat_id,
                     "type": "voice", "file_id": voice.get("file_id"),
                     "duration": voice.get("duration"),
                     "date": message.get("date")})
        send(chat_id, "ویس رسید 🎤 دارم گوش می‌دم و با ویس جواب می‌دم...")
        return
    video = message.get("video")
    if video is not None:
        if sender_id != ADMIN_ID:
            deny_non_admin(chat_id, sender_id, first_name, "ویدیو")
            return
        key = PENDING_PROMPT.pop(sender_id, None)
        ctx = PROMPT_LABELS.get(key, key) if key else None
        queue_inbox({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "video_review", "file_id": video.get("file_id"),
                     "duration": video.get("duration"),
                     "caption": message.get("caption"),
                     "action": key,
                     "text": "ادمین ویدیو برای بررسی فرستاد"
                             + (f" (بخش: {ctx})" if ctx else "")
                             + (f": {message['caption']}"
                                if message.get("caption") else "")
                             + ("؛ زیرنویس فارسی با سبک انتخاب‌شده روی ویدیو بچسبان "
                                "(رونویسی صدا، زمان‌بندی، burn-in با ffmpeg/libass) و "
                                "ویدیوی نهایی + فایل زیرنویس SRT و ASS را در تلگرام بفرست."
                                if (key or "").startswith("subtitle_") else
                                "؛ ویدیو را دانلود و بررسی کن (قلاب، ریتم، کاور/فریم اول، زیرنویس) و نظر و پیشنهاد مشخص در تلگرام بفرست."),
                     "date": message.get("date")})
        send(chat_id, "ویدیو رسید 🎬 بررسیش می‌کنم و نظرم رو می‌گم 🐱")
        return
    if photo:
        if sender_id != ADMIN_ID:
            deny_non_admin(chat_id, sender_id, first_name, "عکس")
            return
        best = photo[-1]
        key = PENDING_PROMPT.pop(sender_id, None)
        ctx = PROMPT_LABELS.get(key, key) if key else None
        queue_inbox({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "photo", "file_id": best.get("file_id"),
                     "caption": message.get("caption"),
                     "action": key,
                     "text": "ادمین عکس/کاور برای بررسی فرستاد"
                             + (f" (بخش: {ctx})" if ctx else "")
                             + (f": {message['caption']}"
                                if message.get("caption") else ""),
                     "date": message.get("date")})
        send(chat_id, "عکس رسید 📸 بررسیش می‌کنم و جواب می‌دم 🐱")
        return
    if text is None:
        return
    if sender_id != ADMIN_ID:
        send(chat_id, "⛔ دسترسی غیرمجاز. این ربات فقط برای ادمین تعریف‌شده است.")
        send(ADMIN_ID, f"پیام جدید برای ربات از {first_name} ({sender_id}):\n{text}")
        print(f"denied {sender_id}", flush=True)
        return

    t = text.strip()
    if t in ("🎨 ساخت عکس", "🎬 ساخت ویدیو"):
        kind = "image" if t == "🎨 ساخت عکس" else "video"
        PENDING_MEDIA[sender_id] = kind
        emoji = "🎨" if kind == "image" else "🎬"
        send(chat_id, f"{emoji} ساخت {MEDIA_KIND_NAMES[kind]}\n"
                      f"توضیح بده چه {MEDIA_KIND_NAMES[kind]}ی بسازم؛ پیام بعدی‌ت "
                      "(متن یا ویس) پرامپت ساخت می‌شه و نتیجه همین‌جا میاد 🐱")
        return
    direct = re.match(r"^(عکس|ویدیو)\s+بساز\s*[:：]?\s*(.+)$", t, re.DOTALL)
    if direct:
        kind = "image" if direct.group(1) == "عکس" else "video"
        PENDING_MEDIA.pop(sender_id, None)
        queue_media(kind, prompt=direct.group(2).strip(),
                    update_id=update["update_id"], date=message.get("date"))
        send(chat_id, f"ثبت شد ✅ دارم {MEDIA_KIND_NAMES[kind]} رو می‌سازم؛ "
                      "نتیجه همین‌جا میاد 🐱")
        return
    if sender_id in PENDING_MEDIA and t not in INSTANT_TEXTS \
            and not t.startswith("/"):
        kind = PENDING_MEDIA.pop(sender_id)
        queue_media(kind, prompt=t, update_id=update["update_id"],
                    date=message.get("date"))
        send(chat_id, f"ثبت شد ✅ دارم {MEDIA_KIND_NAMES[kind]} رو می‌سازم؛ "
                      "نتیجه همین‌جا میاد 🐱")
        return
    if t in INSTANT_TEXTS or t.startswith("/"):
        PENDING_MEDIA.pop(sender_id, None)

    menus={"📋 کارهای من":("📋 کارهای من\nکدام را نشان بدهم؟",TASKS_KEYBOARD),
           "⏰ یادآوری و زمان‌بندی":("⏰ یادآوری و زمان‌بندی",REMIND_KEYBOARD),
           "🔎 جستجو و تحقیق":("🔎 جستجو و تحقیق\nچه نوع جستجویی؟",SEARCH_KEYBOARD),
           "🧰 ابزارها":("🧰 ابزارها\nکدام ابزار؟",TOOLS_KEYBOARD),
           "🗂 فایل‌ها و حافظه":("🗂 فایل‌ها و حافظه",FILES_KEYBOARD),
           "🎛 تنظیمات":("🎛 تنظیمات ربات",SETTINGS_KEYBOARD)}
    cmd_menus={"/tasks":"📋 کارهای من","/remind":"⏰ یادآوری و زمان‌بندی","/search":"🔎 جستجو و تحقیق","/tools":"🧰 ابزارها","/files":"🗂 فایل‌ها و حافظه","/settings":"🎛 تنظیمات"}
    if t in cmd_menus: t=cmd_menus[t]
    if t in CATEGORY_LABELS:
        PENDING_PROMPT.pop(sender_id, None)
        cat_key = CATEGORY_LABELS[t]
        send(chat_id, f"{t}\nکدوم رو می‌خوای؟", category_keyboard(cat_key))
        return
    if t in ("🤖 تنظیمات هوش مصنوعی", "/ai"):
        PENDING_PROMPT.pop(sender_id,None)
        send(chat_id, ai_settings_text(), ai_settings_keyboard()); return
    if t in menus:
        PENDING_PROMPT.pop(sender_id,None)
        send(chat_id,menus[t][0],menus[t][1]); return
    if sender_id in PENDING_PROMPT and t not in INSTANT_TEXTS and not t.startswith("/"):
        key=PENDING_PROMPT.pop(sender_id)
        queue_action(key,update["update_id"],prompt=t)
        send(chat_id,f"ثبت شد ✅ {PROMPT_LABELS.get(key,key)}\nدارم انجامش می‌دهم؛ نتیجه همین‌جا می‌آید 🐱")
        return
    if t == "🗄 بکاپ":
        send(chat_id, "بکاپ و بازگردانی 🗄\n"
                      "«بکاپ کد» و «پشتیبان کامل» فایل زیپ می‌دن (توکن داخلشون نیست).\n"
                      "برای برگردوندن بکاپ: «♻️ بازگردانی از لیست» رو بزن و انتخاب کن، "
                      "یا فایل زیپ بکاپ رو همین‌جا برای ربات بفرست 📤",
             BACKUP_KEYBOARD)
        return
    if t == "📱 شبکه‌های اجتماعی":
        send(chat_id, "📱 شبکه‌های اجتماعی\n"
                      "اینجا کارهای اینستاگرام و فیسبوک رو بررسی و کنترل می‌کنی؛ "
                      "وضعیت ورود، پست‌ها و کامنت‌ها، انتشار و زمان‌بندی، استوری، "
                      "پاسخ به کامنت و گزارش عملکرد.\nکدوم پلتفرم؟",
             SOCIAL_KEYBOARD)
        return
    if t == "📊 گزارش‌ها":
        send(chat_id, "📊 گزارش‌ها\n"
                      "گزارش تسک‌های زمان‌بندی‌شده و پیام‌های خودکار همین‌جا "
                      "در تلگرام برات ارسال می‌شن. برای دیدن گزارش، یکی رو بزن:",
             REPORTS_KEYBOARD)
        return
    if t in ("👤 پروفایل و سهمیه", "/profile"):
        queue_inbox({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "profile",
                     "text": ("درخواست پروفایل و سهمیه از ربات تلگرام: وضعیت "
                              "اشتراک، درصد مصرف سهمیه رایگان هفتگی و زمان ریست "
                              "را با subscription-status بررسی کن و همین‌جا در "
                              "تلگرام بفرست. ایمیل ورود Muse برایت قابل مشاهده "
                              "نیست؛ اگر پرسید شفاف بگو."),
                     "date": message.get("date")}, chat_id, "بررسی پروفایل و سهمیه", "stats")
        return

    if t in ("📈 وضعیت پیج", "/page"):
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "page_status",
                     "text": (f"درخواست وضعیت پیج @{INSTAGRAM_USERNAME} از ربات تلگرام: "
                              "با داشبورد حرفه‌ای اینستاگرام در مرورگر ابری "
                              f"(لاگین {INSTAGRAM_USERNAME}) فالوئر، بازدید ویدیوی "
                              "جدید، وضعیت کامنت پین امروز و استوری ۲۴ ساعت "
                              "گذشته را چک کن و خلاصه فارسی همین‌جا در تلگرام "
                              "بفرست. عدد ساختگی نده؛ هرچه دیده نشد شفاف بگو. "
                              "نکته مهم یا تصمیم کاربر را در حافظه اصلی هم ثبت کن."),
                     "date": message.get("date")}, chat_id, "چک وضعیت پیج از داشبورد", "page")
        return
    if t in ("📌 کامنت پین ویدیوی جدید", "/pin"):
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "pin_now",
                     "text": (f"درخواست کامنت پین از ربات تلگرام: جدیدترین ویدیوی "
                              "@{INSTAGRAM_USERNAME} را در مرورگر ابری چک کن؛ اگر "
                              "کامنت پین ندارد، بر اساس ویدیو و کپشن یک کامنت "
                              "جذاب فارسی با سؤال بنویس، ارسال و پین کن و متن "
                              "دقیق و لینک را همین‌جا در تلگرام گزارش بده. اگر "
                              "از قبل پین دارد، همان را گزارش بده و تکراری نزن. "
                              "در چالش یا هشدار اینستاگرام متوقف شو و گزارش بده."),
                     "date": message.get("date")}, chat_id, "چک ویدیوی جدید و کامنت پین", "pin")
        return
    if t in ("💬 تحلیل کامنت‌های جدید", "/comments"):
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "comments_analysis",
                     "text": (f"درخواست تحلیل کامنت از ربات تلگرام: کامنت‌های "
                              "جدیدترین ویدیوهای @{INSTAGRAM_USERNAME} را در مرورگر "
                              "ابری بخوان و خلاصه فارسی بفرست: مردم چه می‌گویند، "
                              "چه چیزی تکرار می‌شود، درخواست ادامه چقدر است و چه "
                              "چیزی نیاز به پاسخ دارد. فقط تحلیل؛ بدون پاسخ یا "
                              "لایک مگر کاربر جداگانه بخواهد."),
                     "date": message.get("date")}, chat_id, "تحلیل کامنت‌های جدید", "comments")
        return
    if t in ("⭕ استوری‌های ۲۴ ساعت گذشته", "/stories"):
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "stories_24h",
                     "text": (f"درخواست استوری از ربات تلگرام: استوری‌های ۲۴ ساعت "
                              "گذشته @{INSTAGRAM_USERNAME} و بازدید/بیننده هرکدام را "
                              "از داشبورد یا آرشیو استوری در مرورگر ابری چک کن و "
                              "فارسی گزارش بده. عدد ساختگی نده."),
                     "date": message.get("date")}, chat_id, "چک استوری‌های ۲۴ ساعت گذشته", "stories")
        return
    if t == "✅ صف تأیید پاسخ کامنت‌ها":
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "comment_queue",
                     "text": (f"صف تأیید پاسخ کامنت @{INSTAGRAM_USERNAME}: کامنت‌های "
                              "جدید و بی‌پاسخ ویدیوهای اخیر را در مرورگر ابری بخوان، "
                              "برای هرکدام پاسخ فارسی آماده کن و همین‌جا در تلگرام با "
                              "دکمه تأیید/رد بفرست. فقط بعد از تأیید کاربر، پاسخ را "
                              "زیر همان کامنت (threaded، با @username) ارسال کن. "
                              "هرگز دوباره به کسی پاسخ نده و آهسته و با فاصله عمل کن."),
                     "date": message.get("date")}, chat_id, "خوندن کامنت‌های بی‌پاسخ", "comments")
        return
    if t == "🗓 تقویم محتوا و پرونده بعدی":
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "content_calendar",
                     "text": ("تقویم محتوا: قسمت‌های سری فعلی و تاریخ انتشارشان را از "
                              "حافظه و پیج جمع کن، برنامه قسمت‌های بعدی را بچین و اگر "
                              "سری رو به پایان است چند پرونده واقعی پرطرفدار برای سری "
                              "بعدی پیشنهاد بده. خلاصه فارسی همین‌جا در تلگرام بفرست."),
                     "date": message.get("date")}, chat_id, "آماده‌سازی تقویم محتوا", "time")
        return
    if t == "📉 هشدار افت بازدید":
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "view_alert",
                     "text": (f"هشدار افت بازدید @{INSTAGRAM_USERNAME}: بازدید ویدیوی "
                              "جدید را با میانگین ویدیوهای اخیر پیج مقایسه کن؛ اگر "
                              "به‌طور محسوسی پایین‌تر است همین‌جا در تلگرام هشدار بده "
                              "و علت محتمل و اصلاح پیشنهادی (کاور/کپشن/قلاب) را بگو. "
                              "عدد ساختگی نده."),
                     "date": message.get("date")}, chat_id, "مقایسه بازدید با میانگین پیج", "stats")
        return
    if t == "🎨 استوری آماده روزانه":
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "daily_story",
                     "text": ("استوری آماده روزانه: برای ویدیوی امروز/جدیدترین ویدیو یک "
                              "استوری طراحی‌شده ۹:۱۶ بساز و پیش‌نمایش را همین‌جا در "
                              "تلگرام با دکمه تأیید بفرست؛ فقط بعد از تأیید کاربر "
                              "منتشر کن. بدون قاب شمارش معکوس."),
                     "date": message.get("date")}, chat_id, "طراحی استوری امروز", "stories")
        return
    if t == "📩 بررسی دایرکت و تبلیغات":
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "dm_check",
                     "text": (f"بررسی دایرکت @{INSTAGRAM_USERNAME}: دایرکت‌های جدید و "
                              "درخواست‌های تبلیغات/همکاری را چک کن و خلاصه فارسی "
                              "همین‌جا در تلگرام بفرست؛ بدون ارسال هیچ پاسخی بدون "
                              "تأیید کاربر."),
                     "date": message.get("date")}, chat_id, "چک دایرکت و تبلیغات", "comments")
        return
    if t == "👀 رصد پیج‌های مشابه":
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "competitor",
                     "text": ("رصد پیج‌های مشابه: پیج‌های هم‌سبک را بررسی کن، ویدیوهای "
                              "پربازدید اخیر و قالب موفقشان را خلاصه کن و ایده قابل "
                              "استفاده برای پیج ما پیشنهاد بده. فارسی در تلگرام."),
                     "date": message.get("date")}, chat_id, "رصد پیج‌های مشابه", "check")
        return
    if t == "📊 گزارش هفتگی پیج":
        queue_with_progress({"update_id": update["update_id"], "chat_id": ADMIN_ID,
                     "type": "weekly_report",
                     "text": (f"گزارش هفتگی @{INSTAGRAM_USERNAME}: عملکرد ۷ روز گذشته "
                              "(بازدید، فالوئر، بهترین و ضعیف‌ترین ویدیو، کامنت و "
                              "اشتراک) را از داشبورد چک کن و خلاصه فارسی با یک "
                              "پیشنهاد عملی همین‌جا در تلگرام بفرست. عدد ساختگی نده."),
                     "date": message.get("date")}, chat_id, "آماده‌سازی گزارش هفتگی", "stats")
        return
    if t in ("/hide", "🔽 مخفی کردن دکمه‌ها", "مخفی کردن دکمه‌ها"):
        send(chat_id, "دکمه‌ها مخفی شدن 🔽 هر وقت خواستی منو رو ببینی /menu رو بزن 🐱",
             REMOVE_KEYBOARD)
        return
    answer = instant_reply(t, first_name)
    if answer is not None:
        markup = reply_keyboard() if (t.startswith("/start") or t == "/menu") else None
        send(chat_id, answer, markup)
        return
    # Everything else is real work for the Muse agent.
    queue_with_progress({"update_id": update["update_id"], "chat_id": chat_id,
                 "type": "text", "text": text, "date": message.get("date")}, chat_id, "درخواستت رسید", "build")


def handle_update(update):
    callback = update.get("callback_query")
    if callback:
        handle_callback(update, callback)
        return
    message = update.get("message")
    if message:
        handle_message(update, message)


def main():
    # Single-instance lock: a second poller would fight over getUpdates
    # (Telegram 409 conflicts / dropped updates).
    lock_file = open(os.path.join(BASE_DIR, "bot.lock"), "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another bot instance is already running; exiting", flush=True)
        return
    offset = load_offset()
    try:  # command menu in Telegram ( / button )
        call("setMyCommands", {"commands": [
            {"command": "start", "description": "شروع و منوی اصلی"},
            {"command": "menu", "description": "نمایش دکمه‌های منو"},
            {"command": "hide", "description": "مخفی کردن دکمه‌ها"},
            {"command": "page", "description": "وضعیت پیج اینستاگرام"},
            {"command": "pin", "description": "کامنت پین ویدیوی جدید"},
            {"command": "comments", "description": "تحلیل کامنت‌های جدید"},
            {"command": "stories", "description": "استوری‌های ۲۴ ساعت گذشته"},
            {"command": "ai", "description": "تنظیمات هوش مصنوعی"},
            {"command": "status", "description": "وضعیت اتصال ربات"},
            {"command": "help", "description": "راهنما"},
        ]})
    except Exception as exc:
        print("setMyCommands error:", repr(exc), flush=True)
    threading.Thread(target=_progress_heartbeat, daemon=True).start()
    print("bot polling started", flush=True)
    backoff = 2
    while True:
        try:
            payload = {"timeout": 25, "limit": 20,
                       "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                payload["offset"] = offset
            result = call("getUpdates", payload, timeout=40)
            if not result.get("ok"):
                print("getUpdates error:", result, flush=True)
                time.sleep(backoff); backoff = min(backoff * 2, 5)
                continue
            backoff = 2
            for update in result.get("result", []):
                offset = update["update_id"] + 1
                save_offset(offset)
                try:
                    handle_update(update)
                except Exception as exc:  # one bad update must not kill polling
                    print("update error:", repr(exc), flush=True)
        except Exception as exc:  # keep polling through transient errors
            print("poll error:", repr(exc), flush=True)
            time.sleep(backoff); backoff = min(backoff * 2, 5)


if __name__ == "__main__":
    main()
