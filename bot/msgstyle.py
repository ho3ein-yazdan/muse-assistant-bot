#!/usr/bin/env python3
"""Varied, sectioned Telegram message styling (generic, no personal data).

Every call picks a fresh theme: random emoji trio, divider and title
decoration, so fixed bot messages never look identical twice.
"""
import random

THEMES = [
    ("🌌", "✨", "🪐", "━"), ("🔥", "⚡", "🎯", "─"), ("🌙", "⭐", "💫", "┄"),
    ("🚀", "🛰️", "🌠", "═"), ("🎬", "🍿", "🎞️", "─"), ("💎", "🔮", "✨", "━"),
    ("🌊", "🐚", "🫧", "┄"), ("🍀", "🌿", "🦋", "─"), ("🎨", "🖌️", "🌈", "═"),
    ("⚡", "🔋", "💡", "━"), ("🏆", "🎖️", "👑", "─"), ("🧭", "🗺️", "📍", "┄"),
]
SECTION_ICONS = {
    "stories": ["⭕", "📸", "🌅", "🎞️"], "pin": ["📌", "📍", "🔖", "🧷"],
    "video": ["🎬", "📹", "🎥", "▶️"], "comments": ["💬", "🗨️", "💭", "🗣️"],
    "stats": ["📊", "📈", "🔢", "🧮"], "page": ["📱", "🏠", "🌐", "👥"],
    "check": ["🔍", "👀", "🕵️", "🔎"], "build": ["🛠️", "⚙️", "🧩", "🏗️"],
    "done": ["✅", "🎉", "🏁", "💯"], "warn": ["⚠️", "🚨", "🔔", "❗"],
    "info": ["ℹ️", "💡", "📝", "🔖"], "time": ["⏰", "🕐", "📅", "⌛"],
}
WORKING = [
    "دارم روش کار می‌کنم", "شروعش کردم، دارم پیش می‌رم", "در حال انجامشه",
    "دارم بررسیش می‌کنم", "گذاشتمش توی صف انجام", "دارم آماده‌ش می‌کنم",
]
GREETINGS = ["سلام", "درود", "سلام سلام", "هی سلام"]


def theme():
    return random.choice(THEMES)


def header(title, kind="info"):
    a, b, c, div = theme()
    icon = random.choice(SECTION_ICONS.get(kind, SECTION_ICONS["info"]))
    return f"{a} {icon} {title} {b}\n{div * 18}"


def section(title, body, kind="info"):
    return f"{header(title, kind)}\n{body}"


def working(title, kind="check", pct=None):
    a, b, c, div = theme()
    icon = random.choice(SECTION_ICONS.get(kind, SECTION_ICONS["check"]))
    lines = [f"{a} {icon} {title} {b}", div * 18,
             f"{random.choice(WORKING)}… {c}"]
    if pct is not None:
        lines.append(progress_bar(pct))
    return "\n".join(lines)


def progress_bar(pct, width=14):
    pct = max(0, min(100, int(pct)))
    filled = round(width * pct / 100)
    styles = [("█", "░"), ("▰", "▱"), ("●", "○"), ("■", "□")]
    f, e = random.choice(styles)
    face = "🎉" if pct >= 100 else random.choice(["⏳", "⚙️", "🔄", "✨"])
    return f"{face} {f * filled}{e * (width - filled)}  {pct}٪"


def progress_msg(title, pct, note=""):
    a, b, c, div = theme()
    lines = [f"{a} 🛠️ {title} {b}", div * 18, progress_bar(pct)]
    if note:
        lines.append(note)
    if pct >= 100:
        lines.append("✅ تموم شد! گزارش کاملش رو می‌فرستم 🎉")
    return "\n".join(lines)


def kv(pairs):
    dots = random.choice(["•", "▪️", "▸", "◦"])
    return "\n".join(f"{dots} {k}: {v}" for k, v in pairs)


def delta(pct):
    """Change indicator like the table example, but prettier."""
    if pct is None:
        return "➖"
    arrow = "🟢 ▲" if pct > 0 else ("🔴 ▼" if pct < 0 else "⚪ ■")
    return f"{arrow} {abs(pct):.1f}٪"


def report_sections(sections):
    """sections: list of (kind, title, body) -> list of separate messages."""
    return [section(t, b, k) for k, t, b in sections]
