#!/usr/bin/env python3
"""Call the Telegram Bot API using TELEGRAM_BOT_TOKEN from the environment."""

import argparse
import json
import sys
import uuid
import urllib.error
import os
import time
import urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msgstyle as ms


HOST = "api.telegram.org"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("redirect refused, verify the endpoint")


def call(method, payload=None):
    _tok = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not _tok: raise RuntimeError("TELEGRAM_BOT_TOKEN env var is not set")
    surrogate = _tok if _tok.startswith("bot") else "bot" + _tok
    url = f"https://{HOST}/{surrogate}/{method}"
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=120) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(body)
        except json.JSONDecodeError:
            detail = {"description": body}
        return {"ok": False, "http_status": error.code, **detail}


def main():
    parser = argparse.ArgumentParser(description="Telegram Bot API helper")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("get-me", help="Verify the bot token and show the bot profile")

    updates = subparsers.add_parser("get-updates", help="Read pending bot updates")
    updates.add_argument("--offset", type=int)
    updates.add_argument("--limit", type=int, default=20)
    updates.add_argument("--timeout", type=int, default=0)

    send = subparsers.add_parser("send-message", help="Send a text message from the bot")
    send.add_argument("--chat-id", required=True)
    send.add_argument("--text", required=True)
    send.add_argument("--parse-mode", choices=["MarkdownV2", "HTML"])
    send.add_argument("--remove-keyboard", action="store_true",
                      help="Remove the reply keyboard from the client")
    send.add_argument("--approve-buttons", action="store_true",
                      help="Attach inline approve/reject buttons")
    send.add_argument("--reply-to", type=int,
                      help="message_id to reply to (thread the reply)")

    voice = subparsers.add_parser("send-voice", help="Send a voice note from an audio file")
    voice.add_argument("--chat-id", required=True)
    voice.add_argument("--file", required=True)
    voice.add_argument("--caption")
    voice.add_argument("--reply-to", type=int,
                      help="message_id to reply to (thread the reply)")

    photo = subparsers.add_parser("send-photo", help="Send a photo file")
    photo.add_argument("--chat-id", required=True)
    photo.add_argument("--file", required=True)
    photo.add_argument("--caption")
    photo.add_argument("--reply-to", type=int,
                      help="message_id to reply to (thread the reply)")

    video = subparsers.add_parser("send-video", help="Send a video file")
    video.add_argument("--chat-id", required=True)
    video.add_argument("--file", required=True)
    video.add_argument("--caption")
    video.add_argument("--reply-to", type=int,
                      help="message_id to reply to (thread the reply)")

    doc = subparsers.add_parser("send-document", help="Send a document file")
    doc.add_argument("--chat-id", required=True)
    doc.add_argument("--file", required=True)
    doc.add_argument("--caption")
    doc.add_argument("--reply-to", type=int)

    edit = subparsers.add_parser("edit-message", help="Edit a sent message")
    edit.add_argument("--chat-id", required=True); edit.add_argument("--message-id", required=True, type=int); edit.add_argument("--text", required=True)

    pu = subparsers.add_parser("progress-update", help="Edit an existing progress message to a real stage percent")
    pu.add_argument("--chat-id", required=True); pu.add_argument("--message-id", required=True, type=int)
    pu.add_argument("--title", required=True); pu.add_argument("--pct", required=True, type=int)
    pu.add_argument("--note", default="")

    prog = subparsers.add_parser("progress", help="Send progress bar, edit it up to 100%%, then final text")
    prog.add_argument("--chat-id", required=True); prog.add_argument("--title", required=True)
    prog.add_argument("--final", default=""); prog.add_argument("--steps", default="10,35,60,85,100")
    prog.add_argument("--delay", type=float, default=1.2)

    download = subparsers.add_parser("download-file", help="Download a Telegram file by file_id")
    download.add_argument("--file-id", required=True)
    download.add_argument("--out", required=True)

    args = parser.parse_args()
    if args.command == "progress-update":
        result = call("editMessageText", {"chat_id": args.chat_id, "message_id": args.message_id,
                                          "text": ms.progress_msg(args.title, args.pct, args.note)})
        # Record stage so the bot heartbeat never reverts it to the initial %.
        try:
            state_path = os.path.expanduser("data/progress.json")
            try:
                with open(state_path, encoding="utf-8") as f: state = json.load(f)
            except Exception: state = {}
            state[str(args.message_id)] = {"pct": args.pct, "note": args.note, "ts": time.time()}
            tmp = state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f: json.dump(state, f, ensure_ascii=False)
            os.replace(tmp, state_path)
        except Exception:
            pass
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0 if result.get("ok") else 1
    if args.command == "edit-message":
        result = call("editMessageText", {"chat_id": args.chat_id, "message_id": args.message_id, "text": args.text})
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0 if result.get("ok") else 1
    if args.command == "progress":
        steps = [int(x) for x in args.steps.split(",") if x.strip()]
        first = call("sendMessage", {"chat_id": args.chat_id, "text": ms.progress_msg(args.title, steps[0])})
        mid = (first.get("result") or {}).get("message_id")
        for pct in steps[1:]:
            time.sleep(args.delay)
            if mid:
                call("editMessageText", {"chat_id": args.chat_id, "message_id": mid, "text": ms.progress_msg(args.title, pct)})
        if args.final:
            call("sendMessage", {"chat_id": args.chat_id, "text": args.final})
        print(json.dumps({"ok": bool(mid), "message_id": mid}, ensure_ascii=False)); return 0 if mid else 1

    if args.command in ("send-voice", "send-photo", "send-video", "send-document"):
        method = {"send-voice": "sendVoice", "send-photo": "sendPhoto",
                  "send-video": "sendVideo", "send-document": "sendDocument"}[args.command]
        field = {"send-voice": "voice", "send-photo": "photo",
                 "send-video": "video", "send-document": "document"}[args.command]
        _tok=(os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip(); surrogate=_tok if _tok.startswith("bot") else "bot"+_tok
        url = f"https://{HOST}/{surrogate}/{method}"
        boundary = uuid.uuid4().hex
        with open(args.file, "rb") as f:
            data = f.read()
        body = b""
        fields = [("chat_id", str(args.chat_id))]
        if args.reply_to:
            fields.append(("reply_parameters",
                           json.dumps({"message_id": args.reply_to})))
        if args.caption:
            fields.append(("caption", args.caption))
        for name, value in fields:
            body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                     f"name=\"{name}\"\r\n\r\n{value}\r\n").encode()
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
                 f"filename=\"{args.file.split('/')[-1]}\"\r\n"
                 "Content-Type: application/octet-stream\r\n\r\n").encode() + data
        body += f"\r\n--{boundary}--\r\n".encode()
        request = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(request, timeout=120) as response:
            result = json.load(response)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    elif args.command == "download-file":
        info = call("getFile", {"file_id": args.file_id})
        if not info.get("ok"):
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 1
        file_path = info["result"]["file_path"]
        _tok=(os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip(); surrogate=_tok if _tok.startswith("bot") else "bot"+_tok
        url = f"https://{HOST}/file/{surrogate}/{file_path}"
        request = urllib.request.Request(url)
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(request, timeout=120) as response:
            data = response.read()
        with open(args.out, "wb") as f:
            f.write(data)
        print(json.dumps({"ok": True, "out": args.out, "bytes": len(data)}, ensure_ascii=False))
        return 0
    elif args.command == "get-me":
        result = call("getMe")
    elif args.command == "get-updates":
        payload = {"limit": args.limit, "timeout": args.timeout}
        if args.offset is not None:
            payload["offset"] = args.offset
        result = call("getUpdates", payload)
    else:
        payload = {"chat_id": args.chat_id, "text": args.text}
        if args.reply_to:
            payload["reply_parameters"] = {"message_id": args.reply_to}
        if args.parse_mode:
            payload["parse_mode"] = args.parse_mode
        if args.remove_keyboard:
            payload["reply_markup"] = {"remove_keyboard": True}
        if args.approve_buttons:
            payload["reply_markup"] = {"inline_keyboard": [[
                {"text": "✅ تأیید، ادامه بده", "callback_data": "approve"},
                {"text": "❌ رد، انجام نده", "callback_data": "reject"},
            ]]}
        result = call("sendMessage", payload)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
