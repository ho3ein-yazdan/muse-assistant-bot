#!/usr/bin/env python3
"""Gemini TTS helper for the Telegram bot.

Reads GEMINI_API_KEY from the environment (x-goog-api-key header).
Never hard-code or commit the key.

Usage:
  python3 tts.py --text 'سلام' --out /tmp/reply.ogg
  python3 tts.py --text 'سلام' --out /tmp/reply.wav --voice Kore
"""
import argparse
import base64
import json
import os
import struct
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request


HOST = "generativelanguage.googleapis.com"
# the owner's rule: always the newest Google model's free quota first; when
# that quota is exhausted, fall back ONLY one version older, never much older.
DEFAULT_MODEL = "gemini-3.8-flash-tts"
FALLBACK_MODELS = ["gemini-3.1-flash-tts-preview"]
DEFAULT_VOICE = "Kore"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("redirect refused, verify the endpoint")


def pcm_to_wav(pcm: bytes, rate: int = 24000) -> bytes:
    """Wrap raw 16-bit mono PCM in a WAV header."""
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1,
        rate, rate * 2, 2, 16, b"data", len(pcm),
    )
    return header + pcm


def synthesize(text: str, model: str, voice: str, style: str) -> tuple[bytes, str]:
    url = f"https://{HOST}/v1beta/models/{model}:generateContent"
    if model.startswith(("gemini-2.", "gemini-3.1")):
        # Older Gemini TTS models (incl. the 3.1 fallback, verified
        # 2026-12-29) reject speechMetadata and use prebuiltVoiceConfig;
        # carry the style instruction in the prompt text instead.
        payload = {
            "contents": [{"role": "user", "parts": [{"text": f"متن فارسی زیر را با صدای گرم و طبیعی بخوان. سبک خواندن: {style}\n\n{text}"}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}},
                },
            },
        }
    else:
        payload = {
            "contents": [{
                "role": "user",
                "parts": [{
                    "text": text,
                    "speechMetadata": {"style": style},
                }],
            }],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"voice": voice},
                    "languageCode": "fa-IR",
                },
            },
        }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    request.add_header("x-goog-api-key", os.environ.get("GEMINI_API_KEY",""))
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=120) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            err = json.loads(body).get("error", {})
            detail = f"{err.get('status', '')} {err.get('message', '')}".strip()
        except Exception:
            detail = body[:300]
        raise RuntimeError(f"Gemini TTS HTTP {exc.code} [{model}]: {detail}")
    try:
        part = data["candidates"][0]["content"]["parts"][0]
        inline = part.get("inlineData") or part.get("inline_data")
        audio = base64.b64decode(inline["data"])
        mime = inline.get("mimeType") or inline.get("mime_type") or ""
    except Exception:
        raise RuntimeError(f"Gemini TTS: no audio in response [{model}]: {json.dumps(data)[:500]}")
    return audio, mime


def main() -> None:
    parser = argparse.ArgumentParser(description="Gemini TTS to WAV/OGG")
    parser.add_argument("--text", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--voice", default=DEFAULT_VOICE)
    parser.add_argument("--style", default="warm, friendly and natural, speaking Persian")
    args = parser.parse_args()

    models = [args.model] + [m for m in FALLBACK_MODELS if m != args.model]
    errors = []
    for i, model in enumerate(models):
        try:
            audio, mime = synthesize(args.text, model, args.voice, args.style)
            args.model = model
            break
        except Exception as exc:
            errors.append(str(exc))
            # Fall back one version only when the newest model's free
            # quota is exhausted; other errors surface immediately.
            msg = str(exc)
            quota = ("HTTP 429" in msg or "RESOURCE_EXHAUSTED" in msg
                     or "quota" in msg.lower())
            if not quota or i == len(models) - 1:
                raise SystemExit(" | ".join(errors))
    # Newer models return complete WAV; older ones return raw PCM (audio/l16).
    if audio[:4] == b"RIFF":
        wav = audio
    else:
        rate = 24000
        for token in mime.replace(";", " ").split():
            if token.startswith("rate="):
                rate = int(token.split("=", 1)[1])
        wav = pcm_to_wav(audio, rate)

    out = os.path.expanduser(args.out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    if out.lower().endswith((".ogg", ".opus")):
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(wav)
            tmp_path = tmp.name
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", tmp_path,
                 "-c:a", "libopus", "-b:a", "48k", out],
                check=True,
            )
        finally:
            os.unlink(tmp_path)
    else:
        with open(out, "wb") as fh:
            fh.write(wav)
    print(json.dumps({"ok": True, "model": args.model, "voice": args.voice,
                      "mime": mime, "out": out, "bytes": os.path.getsize(out)}))


if __name__ == "__main__":
    main()
